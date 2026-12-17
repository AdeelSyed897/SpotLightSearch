from unittest.mock import Mock

import pytest
from pypdf import PdfWriter

from src.parser import extract_pdf, extract_text, is_supported_file


@pytest.mark.parametrize("name", ["note.txt", "note.MD"])
def test_utf8(write_doc, name):
    path = write_doc(name, "café\nλ")
    assert is_supported_file(path)
    assert extract_text(path) == "café\nλ"


def test_invalid_input(write_doc, docs):
    path = write_doc("code.py", "pass")
    assert not is_supported_file(path)
    with pytest.raises(ValueError):
        extract_text(path)
    with pytest.raises(FileNotFoundError):
        extract_text(docs / "missing.txt")
    with pytest.raises(UnicodeDecodeError):
        extract_text(write_doc("bad.txt", b"\xff"))


def test_empty_pdf(docs):
    path = docs / "blank.PDF"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(path)
    assert extract_pdf(path, word_limit=1).text == ""


def test_pdf_cutoff_stops_extraction(monkeypatch, docs):
    pages = [Mock() for _ in range(4)]
    for page, text in zip(pages, ["one two", " ", "three", "four"]):
        page.extract_text.return_value = text
    monkeypatch.setattr("src.parser.PdfReader", lambda path: Mock(pages=pages))
    path = docs / "sample.pdf"
    path.touch()
    result = extract_pdf(path, word_limit=2)
    assert result.text is None
    assert (result.pages_read, result.total_pages, result.words_at_cutoff) == (3, 4, 3)
    pages[0].extract_text.assert_called_once_with(extraction_mode="layout")
    pages[-1].extract_text.assert_not_called()
    assert extract_pdf(path, word_limit=4).text == extract_text(path) == "one two\nthree\nfour"
