import pytest

from src.chunker import chunk_text


@pytest.mark.parametrize("text", ["", " \n\t "])
def test_no_words(text):
    assert chunk_text(text) == []


def test_overlap_and_partial_tail():
    assert chunk_text("a b\nc d\te f", 3, 1) == ["a b c", "c d e", "e f"]
    assert chunk_text("a b c d", 2, 0) == ["a b", "c d"]


def test_default_boundary():
    words = [str(i) for i in range(151)]
    assert chunk_text(" ".join(words[:150])) == [" ".join(words[:150])]
    assert chunk_text(" ".join(words)) == [" ".join(words[:150]), " ".join(words[120:])]


@pytest.mark.parametrize("size, overlap", [(0, 0), (3, -1), (3, 3), (3, 4)])
def test_invalid_parameters(size, overlap):
    with pytest.raises(ValueError):
        chunk_text("words", size, overlap)
