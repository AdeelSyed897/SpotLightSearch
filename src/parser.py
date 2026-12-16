from dataclasses import dataclass
from pathlib import Path
from pypdf import PdfReader


SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf"}


@dataclass
class PDFResult:
    text: str | None  # None indicates the word limit was exceeded, unlike an empty PDF.
    pages_read: int
    total_pages: int
    words_at_cutoff: int | None = None


def extract_pdf(path: Path, *, mode="layout", word_limit: int | None = None) -> PDFResult:
    reader = PdfReader(path)
    total = len(reader.pages)
    pages = []
    words = 0
    for number, page in enumerate(reader.pages, 1):
        text = page.extract_text(extraction_mode=mode)
        if not text or not text.strip():
            continue
        if word_limit is not None:
            # Joining pages with newlines preserves these split() boundaries.
            words += len(text.split())
            if words > word_limit:
                return PDFResult(None, number, total, words)
        pages.append(text)
    return PDFResult("\n".join(pages), total, total)


def extract_text(file_path: str | Path) -> str:
    path = Path(file_path).expanduser()

    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    extension = path.suffix.lower()

    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {extension}")

    if extension == ".pdf":
        return extract_pdf(path).text

    # Handle .txt, and .md files
    return path.read_text(encoding="utf-8")

def is_supported_file(file_path: str | Path) -> bool:
    path = Path(file_path)
    return path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
