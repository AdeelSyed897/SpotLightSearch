from src.search_engine import SearchEngine


def test_retrieval_and_disappearance(indexer, write_doc):
    path = write_doc("agreement.md", "monthly rent " * 100)
    indexer.index_file(path)
    # Fill the candidate pool so retrieval requires a meaningful query vector.
    other = write_doc("garden.txt", "flowers " * 2600)
    indexer.index_file(other)
    engine = SearchEngine()
    try:
        assert engine.keyword_search("rent") == [str(path)]
        assert engine.keyword_search("agreement.md") == [str(path)]
        assert engine.semantic_search("housing lease").count(str(path)) == 1
    finally:
        engine.sqlite_store.close()

    indexer.remove_file(path)
    reopened = SearchEngine()
    try:
        assert not reopened.keyword_search("rent")
        assert not reopened.keyword_search("agreement.md")
        assert str(path) not in reopened.semantic_search("housing lease")
        assert reopened.keyword_search("flowers") == [str(other)]
    finally:
        reopened.sqlite_store.close()


def test_open_reader_sees_removal(indexer, write_doc):
    path = write_doc("agreement.md", "monthly rent")
    indexer.index_file(path)
    engine = SearchEngine()
    try:
        assert str(path) in engine.semantic_search("housing")
        indexer.remove_file(path)
        assert not engine.keyword_search("rent")
        assert str(path) not in engine.semantic_search("housing")
    finally:
        engine.sqlite_store.close()


def test_open_reader_sees_first_table_and_later_writes(indexer, write_doc):
    engine = SearchEngine()
    try:
        assert engine.semantic_search("housing") == []
        garden = write_doc("garden.txt", "flowers " * 2600)
        indexer.index_file(garden)
        assert engine.semantic_search("housing") == [str(garden)]

        agreement = write_doc("agreement.md", "monthly rent")
        indexer.index_file(agreement)
        assert engine.semantic_search("housing")[0] == str(agreement)

        write_doc("garden.txt", "lease")
        indexer.index_file(garden)
        hits = engine.vector_store.search(engine.embedder.embed_chunks(["housing"])[0])
        assert len(hits) == 2
        assert all(hit["_distance"] < 1e-6 for hit in hits)
    finally:
        engine.sqlite_store.close()
