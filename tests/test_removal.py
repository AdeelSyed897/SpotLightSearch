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


@pytest.mark.parametrize("error", [PermissionError, OSError])
def test_unverified_deletion_preserves_index(indexer, write_doc, check_file, monkeypatch, error):
    path = write_doc("note.md", "garden")
    indexer.index_file(path)
    with monkeypatch.context() as patch:
        patch.setattr(type(path), "lstat", Mock(side_effect=error("unavailable")))
        indexer.remove_file(path, only_if_missing=True)
    check_file(path, 1)


def test_missing_parent_preserves_index(indexer, write_doc, check_file):
    path = write_doc("sub/note.md", "garden")
    indexer.index_file(path)
    moved = path.parent.rename(path.parent.with_name("away"))
    indexer.remove_file(path, only_if_missing=True)
    moved.rename(path.parent)
    check_file(path, 1)


def test_stale_delete_preserves_existing_entry(indexer, write_doc, check_file):
    path = write_doc("note.md", "garden")
    indexer.index_file(path)
    indexer.remove_file(path, only_if_missing=True)
    check_file(path, 1)


def test_symlink_created_during_delete_cannot_redirect_removal(indexer, write_doc, check_file, monkeypatch):
    path = write_doc("gone.md", "garden")
    target = write_doc("target.md", "lease")
    indexer.index_file(path)
    indexer.index_file(target)
    path.unlink()
    remove = indexer.sqlite_store.remove_file

    def replace_then_remove(key):
        path.symlink_to(target)
        remove(key)

    monkeypatch.setattr(indexer.sqlite_store, "remove_file", replace_then_remove)
    indexer.remove_file(path, only_if_missing=True)
    path.unlink()
    check_file(path, 0, present=False)
    check_file(target, 1)


def test_directory_removal_retries_after_vector_failure(indexer, write_doc, check_file, monkeypatch):
    path = write_doc("O'Brien_%/sub/你好.txt", "garden")
    sibling = write_doc("O'Brien_%0/other.txt", "lease")
    directory = path.parent.parent
    for item in (path, sibling):
        indexer.index_file(item)
    directory.rename(directory.with_name("away"))
    with monkeypatch.context() as patch:
        failure = Mock(side_effect=RuntimeError("write failed"))
        patch.setattr(indexer.vector_store, "remove_directory", failure)
        with pytest.raises(RuntimeError, match="write failed"):
            indexer.remove_directory(directory)
    assert indexer.sqlite_store.get_file_mtime(path) is None
    assert indexer.vector_store.table.count_rows() == 2
    indexer.remove_directory(directory)
    indexer.remove_directory(directory)
    check_file(path, 0, present=False)
    check_file(sibling, 1)


def test_directory_removal_skips_uncertain_paths(indexer, write_doc, check_file, monkeypatch):
    path = write_doc("parent/CS/notes.md", "garden")
    indexer.index_file(path)
    directory = path.parent
    indexer.remove_directory(directory)
    with monkeypatch.context() as patch:
        patch.setattr(type(path), "lstat", Mock(side_effect=PermissionError("denied")))
        indexer.remove_directory(directory)
    moved = directory.parent.rename(directory.parent.with_name("away"))
    indexer.remove_directory(directory)
    moved.rename(directory.parent)
    check_file(path, 1)
