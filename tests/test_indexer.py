import uuid
from unittest.mock import Mock

import pytest

from src.indexer import Indexer


def test_scan_filters_and_restart(docs, write_doc, indexer, check_file, monkeypatch):
    path = write_doc("sub/Note.MD", "first")
    for name in (".git/a.txt", "node_modules/b.txt", "source.py"):
        write_doc(name, "ignored")
    summary = indexer.index_directory(docs)
    assert (summary.discovered, summary.indexed, summary.chunks) == (1, 1, 1)
    check_file(path, 1)

    restarted = Indexer()
    try:
        monkeypatch.setattr("src.indexer.extract_text", Mock(side_effect=AssertionError))
        summary = restarted.index_directory(docs)
        assert (summary.unchanged, summary.indexed, summary.failed) == (1, 0, 0)
    finally:
        restarted.sqlite_store.close()


def test_tier_transitions_and_ids(indexer, docs, write_doc, check_file):
    for words, tier, chunks in [(30030, 1, 250), (30031, 2, 251), (120030, 2, 1000),
                                (120031, 3, 1001), (1, 1, 1), (0, 1, 0)]:
        path = write_doc("report.txt", "token " * words)
        summary = indexer.index_directory(docs)
        assert summary.tiers == {tier: 1}
        positions = range(chunks)
        if tier == 2:
            positions = [round(i * (chunks - 1) / 249) for i in range(250)]
        elif tier == 3:
            positions = []
        assert summary.chunks == len(positions)
        ids = check_file(path, len(positions))
        assert ids == {str(uuid.uuid5(uuid.NAMESPACE_URL, f"{path}:{i}")) for i in positions}
        assert bool(indexer.sqlite_store.search("token")) == bool(positions)


def test_pdf_cutoff_clears_prior_content(indexer, docs, write_doc, check_file, monkeypatch):
    page = Mock()
    monkeypatch.setattr("src.parser.PdfReader", lambda path: Mock(pages=[page]))
    path = write_doc("book.PDF", "")
    page.extract_text.return_value = "chapter"
    assert indexer.index_file(path) == 1
    write_doc(path.name, "changed")
    page.extract_text.return_value = "word " * 120031
    monkeypatch.setattr("src.indexer.chunk_text", Mock(side_effect=AssertionError))
    assert indexer.index_directory(docs).tiers == {3: 1}
    check_file(path, 0)


def test_read_failure_keeps_old_version_and_retries(indexer, docs, write_doc, check_file):
    path = write_doc("note.md", "original")
    indexer.index_file(path)
    stamp = path.stat().st_mtime_ns
    write_doc(path.name, b"\xff")
    bad = write_doc("broken.pdf", "invalid")
    good = write_doc("good.txt", "healthy")
    summary = indexer.index_directory(docs)
    assert {name for name, reason in summary.failures} == {str(path), str(bad)}
    check_file(good, 1)
    check_file(bad, 0, present=False)
    assert indexer.sqlite_store.get_file_mtime(path) == stamp
    assert indexer.sqlite_store.search("original")
    assert indexer.vector_store.table.count_rows() == 2
    with pytest.raises(UnicodeDecodeError):
        indexer.index_file(path)
    write_doc(path.name, "replacement")
    summary = indexer.index_directory(docs)
    assert (summary.indexed, summary.unchanged, summary.failed) == (1, 1, 1)
    assert not indexer.sqlite_store.search("original")
    assert indexer.sqlite_store.search("replacement")
    check_file(path, 1)


@pytest.mark.parametrize("component, method", [
    ("embedder", "embed_chunks"), ("sqlite_store", "add_chunks"), ("vector_store", "add_chunks")
])
def test_failure_propagates_and_retry_repairs(indexer, docs, write_doc, check_file, monkeypatch,
                                              component, method):
    path = write_doc("note.md", "before")
    indexer.index_file(path)
    stamp = path.stat().st_mtime_ns
    write_doc(path.name, "after " * 151)
    with monkeypatch.context() as patch:
        patch.setattr(getattr(indexer, component), method, Mock(side_effect=RuntimeError("stop")))
        with pytest.raises(RuntimeError, match="stop"):
            indexer.index_directory(docs)
    assert indexer.sqlite_store.get_file_mtime(path) == stamp
    assert indexer.index_file(path) == 2
    check_file(path, 2)
    assert not indexer.sqlite_store.search("before")
