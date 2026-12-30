import os
from unittest.mock import Mock


def test_offline_changes_and_repeat_scan(indexer, docs, write_doc, check_file, monkeypatch):
    root = docs / "CS"
    stable = write_doc("CS/keep.md", "garden")
    edited = write_doc("CS/edit.txt", "original")
    moved = write_doc("CS/old.md", "rent")
    gone = write_doc("CS/gone.txt", "lost")
    sibling = write_doc("CS2223/keep.md", "outside")
    indexer.index_directory(docs)
    original_ids = check_file(stable, 1)
    write_doc("CS/edit.txt", "replacement")
    renamed = moved.rename(root / "new.md")
    gone.unlink()
    added = write_doc("CS/empty.txt", "")
    write_doc("CS/.git/ignored.md", "ignored")
    write_doc("CS/bad.txt", b"\xff")

    with monkeypatch.context() as patch:
        patch.setattr(indexer.sqlite_store, "get_file_mtime", Mock(side_effect=AssertionError))
        summary = indexer.reconcile_directory(root)
    assert (summary.indexed, summary.unchanged, summary.failed) == (3, 1, 1)
    assert check_file(stable, 1) == original_ids
    assert not indexer.sqlite_store.search("original")
    assert indexer.sqlite_store.search("replacement")[0][0] == str(edited)
    check_file(renamed, 1)
    check_file(added, 0)
    check_file(sibling, 1)
    for path in (gone, moved):
        check_file(path, 0, present=False)
    summary = indexer.reconcile_directory(root)
    assert (summary.indexed, summary.unchanged, summary.failed) == (0, 4, 1)


def test_one_bulk_delete_per_missing_subtree(indexer, docs, write_doc, check_file, monkeypatch):
    paths = [write_doc(name, "rent") for name in ("CS/a/b.md", "CS/c.txt", "CS2223/sub/d.md")]
    indexer.index_directory(docs)
    (docs / "CS").rename(docs.parent / "away")
    (docs / "CS2223/sub").rename(docs.parent / "elsewhere")
    remove = Mock(wraps=indexer.remove_directory)
    monkeypatch.setattr(indexer, "remove_directory", remove)
    indexer.reconcile_directory(docs)
    assert [call.args[0] for call in remove.call_args_list] == [docs / "CS", docs / "CS2223/sub"]
    for path in paths:
        check_file(path, 0, present=False)


def test_failed_scan_preserves_blocked_subtree(indexer, docs, write_doc, monkeypatch):
    hidden = write_doc("private/notes.md", "rent")
    gone = write_doc("gone.txt", "garden")
    indexer.index_directory(docs)
    hidden.unlink()
    gone.unlink()
    scandir = os.scandir

    def denied(path):
        if str(path) == str(hidden.parent):
            raise PermissionError(13, "Access denied", str(path))
        return scandir(path)

    monkeypatch.setattr(os, "scandir", denied)
    summary = indexer.reconcile_directory(docs)
    assert summary.directory_errors[0][0] == str(hidden.parent)
    assert set(indexer.sqlite_store.get_indexed_files(docs)) == {str(hidden)}


def test_root_replaced_during_scan_preserves_inventory(indexer, docs, write_doc, monkeypatch):
    path = write_doc("note.txt", "rent")
    indexer.index_file(path)

    def swap(root, onerror):
        root.rename(root.with_name("away"))
        root.mkdir()
        return iter(())

    monkeypatch.setattr(os, "walk", swap)
    summary = indexer.reconcile_directory(docs)
    assert summary.directory_errors
    assert str(path) in indexer.sqlite_store.get_indexed_files(docs)


def test_reconcile_tier_changes_and_failed_refresh(indexer, docs, write_doc, check_file):
    path = write_doc("large.txt", "word " * 30031)
    assert indexer.reconcile_directory(docs).tiers == {2: 1}
    check_file(path, 250)
    write_doc("large.txt", "word " * 120031)
    assert indexer.reconcile_directory(docs).tiers == {3: 1}
    check_file(path, 0)
    write_doc("large.txt", "garden")
    assert indexer.reconcile_directory(docs).tiers == {1: 1}
    check_file(path, 1)
    stamp = path.stat().st_mtime_ns
    write_doc("large.txt", b"\xff")
    assert indexer.reconcile_directory(docs).failed == 1
    assert indexer.sqlite_store.get_file_mtime(path) == stamp
    assert indexer.sqlite_store.search("garden")
    assert indexer.vector_store.table.count_rows() == 1
