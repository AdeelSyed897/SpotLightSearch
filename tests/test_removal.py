import sqlite3
from unittest.mock import Mock

import pytest


def test_removal_is_path_specific_and_repeatable(indexer, write_doc, check_file):
    path = write_doc("O'Brien.txt", "word " * 151)
    other = write_doc("sub/O'Brien.txt", "garden")
    indexer.remove_file(path)
    indexer.index_file(path)
    indexer.index_file(other)
    original = check_file(path, 2)
    indexer.remove_file(path)
    check_file(path, 0, present=False)
    assert path.exists()
    assert indexer.index_file(path) == 2
    assert check_file(path, 2) == original
    path.unlink()
    indexer.remove_file(path)
    indexer.remove_file(path)
    check_file(path, 0, present=False)
    check_file(other, 1)


@pytest.mark.parametrize("words, count", [(0, 0), (30031, 250), (120031, 0)])
def test_remove_sampled_or_filename_only(indexer, write_doc, check_file, words, count):
    path = write_doc("large.txt", "token " * words)
    indexer.index_file(path)
    check_file(path, count)
    indexer.remove_file(path)
    check_file(path, 0, present=False)


def test_sqlite_removal_rolls_back(indexer, write_doc, check_file):
    path = write_doc("sample.txt", "content")
    indexer.index_file(path)
    indexer.sqlite_store.conn.execute("""
        CREATE TEMP TRIGGER block BEFORE DELETE ON indexed_files
        BEGIN SELECT RAISE(ABORT, 'blocked'); END
    """)
    with pytest.raises(sqlite3.IntegrityError, match="blocked"):
        indexer.remove_file(path)
    check_file(path, 1)


def test_vector_failure_after_sqlite_delete_is_retryable(indexer, write_doc, check_file, monkeypatch):
    path = write_doc("sample.txt", "content")
    indexer.index_file(path)
    with monkeypatch.context() as patch:
        patch.setattr(indexer.vector_store, "remove_file", Mock(side_effect=RuntimeError("stop")))
        with pytest.raises(RuntimeError, match="stop"):
            indexer.remove_file(path)
    assert indexer.sqlite_store.get_file_mtime(path) is None
    assert not indexer.sqlite_store.search("content")
    assert indexer.vector_store.table.count_rows() == 1
    indexer.remove_file(path)
    check_file(path, 0, present=False)
