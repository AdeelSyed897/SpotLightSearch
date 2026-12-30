import logging
import os
import stat
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pypdf.errors import DependencyError, PyPdfError
from tqdm import tqdm

from src.parser import SUPPORTED_EXTENSIONS, extract_pdf, extract_text
from src.chunker import CHUNK_OVERLAP, CHUNK_SIZE, chunk_text
from src.embedder import Embedder
from src.sqlite_store import SQLiteStore
from src.vector_store import VectorStore

logger = logging.getLogger(__name__)

IGNORED_DIRECTORIES = {".git", ".venv","venv","node_modules","__pycache__",}
TIER_1_MAX_CHUNKS = 250
TIER_2_MAX_CHUNKS = 1000
TIER_2_SAMPLE_SIZE = 250
PDF_WORD_LIMIT = CHUNK_SIZE + (TIER_2_MAX_CHUNKS - 1) * (CHUNK_SIZE - CHUNK_OVERLAP)


@dataclass
class FileResult:
    status: str
    tier: int = 0
    chunks: int = 0
    error: Exception | None = None


@dataclass
class IndexSummary:
    discovered: int = 0
    unchanged: int = 0
    chunks: int = 0
    tiers: Counter = field(default_factory=Counter)
    failures: list[tuple[str, str]] = field(default_factory=list)
    directory_errors: list[tuple[str, str]] = field(default_factory=list)
    elapsed: float = 0

    @property
    def indexed(self):
        return sum(self.tiers.values())

    @property
    def failed(self):
        return len(self.failures)

    def report(self, heading):
        print(f"\n{heading}  ({self.elapsed:.1f}s)")
        print(f"Discovered: {self.discovered}   Indexed: {self.indexed}   "
              f"Unchanged: {self.unchanged}   Failed: {self.failed}")
        print(f"Tier 1: {self.tiers[1]}   Tier 2: {self.tiers[2]}   "
              f"Tier 3: {self.tiers[3]}   Chunks written: {self.chunks:,}")
        for label, errors in (("Failed files", self.failures), ("Skipped directories", self.directory_errors)):
            if errors:
                print(f"\n{label}:")
                for path, reason in errors:
                    print(f"  {path} — {reason}")


class Indexer:
    def __init__(self):
        self.embedder = Embedder()
        self.sqlite_store = SQLiteStore()
        try:
            self.vector_store = VectorStore()
        except Exception:
            self.sqlite_store.close()
            raise

    def index_file_result(self, file_path: str | Path) -> FileResult:
        """Return input failures as results and propagate model and storage errors."""
        return self._index_file(Path(file_path).expanduser())

    def index_file(self, file_path: str | Path) -> int:
        result = self.index_file_result(file_path)
        if result.error is not None:
            raise result.error
        return result.chunks

    def remove_file(self, file_path: str | Path, *, only_if_missing: bool = False) -> None:
        """Forget one indexed path. Refresh regular files that survived a watcher delete."""
        path = Path(file_path).expanduser()
        if only_if_missing:
            path = path.absolute()
            state = self._deletion_state(path)
            if state == "regular":
                # Atomic replacements can preserve the old mtime and end with DELETE.
                result = self._index_file(path, force_refresh=True)
                if result.error is not None:
                    logger.warning("Could not refresh %s: %s", path, result.error)
                return
            if state != "missing":
                return
        else:
            path = path.resolve()

        # Use one key for both stores and clear the mtime first for retries.
        self.sqlite_store.remove_file(str(path))
        self.vector_store.remove_file(str(path))

    def _deletion_state(self, path: Path) -> Literal["missing", "regular", "skip"]:
        """Check the parent and inspect the leaf without following symlinks."""
        try:
            if path.parent.resolve(strict=True) != path.parent or not path.parent.is_dir():
                logger.warning("Unsafe deletion parent: %s", path.parent)
                return "skip"
            try:
                info = path.lstat()
            except FileNotFoundError:
                # The parent could have disappeared during the check.
                path.parent.stat()
                return "missing"
        except (OSError, RuntimeError) as error:
            logger.warning("Could not verify deletion of %s: %s", path, error)
            return "skip"
        return "regular" if stat.S_ISREG(info.st_mode) else "skip"

    def remove_directory(self, directory: str | Path) -> None:
        """Forget descendants only after confirming the directory is gone."""
        path = Path(directory).expanduser().absolute()
        if self._deletion_state(path) != "missing":
            return

        # In binary order '0' immediately follows '/', bounding the exact subtree.
        lower = str(path) + "/"
        upper = str(path) + "0"
        self.sqlite_store.remove_directory(lower, upper)
        self.vector_store.remove_directory(lower, upper)

    def _index_file(self, path: Path, *, force_refresh: bool = False) -> FileResult:
        try:
            if force_refresh:
                if path.resolve(strict=True) != path:
                    return FileResult("failed", error=ValueError("Redirected replacement path"))
                info = path.lstat()
            else:
                path = path.resolve()
                info = path.stat()
        except (FileNotFoundError, PermissionError, NotADirectoryError) as error:
            return FileResult("failed", error=error)

        if not stat.S_ISREG(info.st_mode):
            return FileResult("failed", error=ValueError("Not a regular file"))
        if not force_refresh and self.sqlite_store.get_file_mtime(str(path)) == info.st_mtime_ns:
            logger.debug("Unchanged: %s", path)
            return FileResult("unchanged")

        # Only input errors are recoverable. Never hide a storage or model failure.
        try:
            if path.suffix.lower() == ".pdf":
                text = extract_pdf(path, word_limit=PDF_WORD_LIMIT).text
            else:
                text = extract_text(path)
        except (PyPdfError, DependencyError, UnicodeDecodeError, FileNotFoundError, PermissionError,
                IsADirectoryError, NotADirectoryError) as error:
            return FileResult("failed", error=error)

        if text is None:
            chunks = []
            tier = 3
            logger.debug("Tier 3: %s exceeded %s words", path, PDF_WORD_LIMIT)
        else:
            chunks = chunk_text(text)
            tier = self._determine_tier(len(chunks))
            logger.debug("Tier %s: %s (%s chunks)", tier, path, len(chunks))
        self.sqlite_store.add_file(str(path))
        if tier == 1:
            count = self._index_tier_1(path, chunks)
        elif tier == 2:
            count = self._index_tier_2(path, chunks)
        else:
            count = self._index_tier_3(path)

        self.sqlite_store.set_file_mtime(str(path), info.st_mtime_ns)
        return FileResult("indexed", tier, count)

    def index_directory(self, directory_path: str) -> IndexSummary:
        root = Path(directory_path).expanduser()
        if not root.is_dir():
            raise NotADirectoryError(f"Directory not found: {root}")

        summary = IndexSummary()
        start = time.monotonic()
        paths = []

        def directory_error(error):
            if not isinstance(error, (FileNotFoundError, PermissionError, NotADirectoryError)):
                raise error
            summary.directory_errors.append((error.filename, error.strerror))

        print(f"Scanning {root}...", flush=True)
        heading = "Indexing stopped"
        pdf_logger = logging.getLogger("pypdf")
        previous_level = pdf_logger.level
        try:
            for folder, dirs, files in os.walk(root, onerror=directory_error):
                dirs[:] = [d for d in dirs if d not in IGNORED_DIRECTORIES]
                for name in files:
                    if Path(name).suffix.lower() in SUPPORTED_EXTENSIONS:
                        paths.append(Path(folder) / name)
                        summary.discovered += 1

            if not logger.isEnabledFor(logging.DEBUG):
                pdf_logger.setLevel(max(logging.ERROR, pdf_logger.getEffectiveLevel()))
            with tqdm(total=len(paths), desc="Indexing", unit="file", disable=None if paths else True,
                      dynamic_ncols=True, postfix=f"{len(paths)} left") as bar:
                for i, path in enumerate(paths, 1):
                    result = self._index_file(path)
                    if result.error is not None:
                        reason = " ".join(str(result.error).split())[:160]
                        summary.failures.append((str(path), f"{type(result.error).__name__}: {reason}"))
                    elif result.status == "unchanged":
                        summary.unchanged += 1
                    else:
                        summary.tiers[result.tier] += 1
                        summary.chunks += result.chunks
                    bar.set_postfix_str(f"{len(paths) - i} left", refresh=False)
                    bar.update()
            heading = "Indexing complete"
        except KeyboardInterrupt:
            heading = "Indexing interrupted"
            raise
        finally:
            pdf_logger.setLevel(previous_level)
            summary.elapsed = time.monotonic() - start
            summary.report(heading)
        return summary

    def _determine_tier(self, chunk_count: int) -> int:
        if chunk_count <= TIER_1_MAX_CHUNKS:
            return 1

        if chunk_count <= TIER_2_MAX_CHUNKS:
            return 2

        return 3


    def _index_tier_1(self, path: Path, chunks: list[str]):
        indexed_chunks = list(enumerate(chunks))

        selected_chunks = [
            chunk
            for original_index, chunk in indexed_chunks
        ]
        chunk_ids = [
            str(
                uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"{path}:{original_index}"
                )
            )
            for original_index, chunk in indexed_chunks
        ]

        vectors = self.embedder.embed_chunks(selected_chunks)

        self.sqlite_store.add_chunks(
            str(path),
            selected_chunks,
            chunk_ids
        )

        self.vector_store.add_chunks(
            str(path),
            selected_chunks,
            vectors,
            chunk_ids
        )

        return len(selected_chunks)


    def _index_tier_2(self, path: Path, chunks: list[str]):
        indexed_chunks = self._sample_chunks(
            chunks,
            TIER_2_SAMPLE_SIZE
        )

        selected_chunks = [
            chunk
            for original_index, chunk in indexed_chunks
        ]

        chunk_ids = [
            str(
                uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"{path}:{original_index}"
                )
            )
            for original_index, chunk in indexed_chunks
        ]

        vectors = self.embedder.embed_chunks(selected_chunks)

        self.sqlite_store.add_chunks(
            str(path),
            selected_chunks,
            chunk_ids
        )

        self.vector_store.add_chunks(
            str(path),
            selected_chunks,
            vectors,
            chunk_ids
        )

        return len(selected_chunks)


    def _index_tier_3(self, path: Path):
        self.sqlite_store.add_chunks(
            str(path),
            [],
            []
        )

        self.vector_store.remove_file(
            str(path)
        )

        return 0


    def _sample_chunks(
        self,
        chunks: list[str],
        sample_size: int
    ) -> list[tuple[int, str]]:

        if len(chunks) <= sample_size:
            return list(enumerate(chunks))

        sampled = []

        for i in range(sample_size):
            index = round(
                i * (len(chunks) - 1) / (sample_size - 1)
            )

            sampled.append(
                (index, chunks[index])
            )

        return sampled
