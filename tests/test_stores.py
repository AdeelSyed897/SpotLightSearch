import pytest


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
