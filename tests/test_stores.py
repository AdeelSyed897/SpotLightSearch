import pytest


def test_indexed_files_returns_ordered_descendants_including_missing_files(indexer, docs):
    store = indexer.sqlite_store
    root = docs / "CS_%'s"
    nested = root / "sub/講義.md"
    first = root / "a.txt"
    stamp = 1_700_000_000_123_456_789
    store.set_file_mtime(nested, stamp)
    store.set_file_mtime(docs / "CS_%'s0/other.txt", 1)
    store.set_file_mtime(root, 2)
    store.set_file_mtime(first, 0)

    inventory = store.get_indexed_files(str(root) + "/")
    assert list(inventory.items()) == [(str(first), 0), (str(nested), stamp)]
    assert store.get_indexed_files(docs / "empty") == {}


def test_indexed_files_handles_filesystem_root(indexer, docs):
    store = indexer.sqlite_store
    path = docs / "notes.txt"
    store.set_file_mtime(path, 42)
    assert store.get_indexed_files("/") == {str(path): 42}


def test_sqlite_rejects_mismatched_ids_without_replacing(indexer, write_doc):
    path = write_doc("book.txt", "original")
    store = indexer.sqlite_store
    store.add_chunks(path, ["original"], ["id"])
    with pytest.raises(ValueError):
        store.add_chunks(path, ["replacement"], [])
    assert store.search("original")[0][:3] == (str(path), 0, "original")
    assert not store.search("replacement")


@pytest.mark.parametrize("vectors, ids", [([], ["id"]), ([[1.0] * 384], []), ([[1.0]], ["id"])])
def test_vector_validation_preserves_data(indexer, write_doc, vectors, ids):
    path = write_doc("sample.txt", "original")
    store = indexer.vector_store
    vector = [1.0] * 384
    assert store.search(vector) == []
    store.add_chunks(path, ["original"], [vector], ["original"])
    with pytest.raises(ValueError):
        store.add_chunks(path, ["changed"], vectors, ids)
    assert [row["chunk_id"] for row in store.search(vector)] == ["original"]
