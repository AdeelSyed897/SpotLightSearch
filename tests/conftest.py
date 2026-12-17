import os

import numpy as np
import pytest

from src.indexer import Indexer


class SyntheticModel:
    """Map related words to one direction and unrelated text to another."""

    def embed(self, chunks, *, batch_size):
        for chunk in chunks:
            vector = np.zeros(384, dtype=np.float32)
            housing = {"rent", "lease", "housing"} & set(chunk.casefold().split())
            vector[0 if housing else 1] = 1
            yield vector


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch, request):
    # Both stores resolve their default paths relative to the working directory.
    monkeypatch.chdir(tmp_path)
    if request.node.get_closest_marker("slow") is None:
        monkeypatch.setattr("src.embedder.TextEmbedding", lambda model_name: SyntheticModel())


@pytest.fixture
def docs(tmp_path):
    directory = tmp_path.resolve() / "docs"
    directory.mkdir()
    return directory


@pytest.fixture
def write_doc(docs):
    def write(name, content):
        path = docs / name
        path.parent.mkdir(parents=True, exist_ok=True)
        previous = path.stat().st_mtime_ns if path.exists() else 0
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        if previous:
            stamp = previous + 1_000_000_000
            os.utime(path, ns=(stamp, stamp))
        return path

    return write


@pytest.fixture
def indexer():
    instance = Indexer()
    try:
        yield instance
    finally:
        instance.sqlite_store.close()


@pytest.fixture
def check_file(indexer):
    """Check one path across both FTS tables, the manifest and all vector rows."""
    def check(path, count, *, present=True):
        key = str(path.resolve())
        db = indexer.sqlite_store.conn
        rows = db.execute("SELECT chunk_id FROM chunks_fts WHERE file_path = ?", (key,))
        ids = [row[0] for row in rows]
        table = indexer.vector_store.table
        records = table.to_arrow().select(["file_path", "chunk_id"]).to_pylist() if table is not None else []
        assert sorted(ids) == sorted(row["chunk_id"] for row in records if row["file_path"] == key)
        assert len(ids) == len(set(ids)) == count
        names = db.execute("SELECT file_name FROM files_fts WHERE file_path = ?", (key,)).fetchall()
        assert names == ([(path.name,)] if present else [])
        expected = path.stat().st_mtime_ns if present else None
        assert indexer.sqlite_store.get_file_mtime(key) == expected
        return set(ids)

    return check
