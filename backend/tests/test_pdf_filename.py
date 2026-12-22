import pytest

from app.core.pdf.filename import content_disposition, display_filename


def test_a_readable_name_keeps_its_words_and_loses_anything_that_is_not_text():
    assert display_filename("Journal entry no. 2 - Blixten") == "Journal entry no. 2 - Blixten.pdf"
    assert display_filename("Entry 3 - ../../etc/passwd\r\n") == "Entry 3 - .. .. etc passwd.pdf"  # no path separator or line break survives
    assert display_filename("///") == "document.pdf"
    assert len(display_filename("x" * 500)) <= 104


def test_the_header_carries_an_ascii_name_and_the_real_name_when_they_differ():
    assert content_disposition("Journal entry no. 2 - Blixten.pdf") == 'attachment; filename="Journal entry no. 2 - Blixten.pdf"'
    header = content_disposition("Journalanteckning nr 2 - Älvan.pdf")
    assert header == "attachment; filename=\"Journalanteckning nr 2 - Alvan.pdf\"; filename*=UTF-8''Journalanteckning%20nr%202%20-%20%C3%84lvan.pdf"
    assert "\n" not in header and "\r" not in header


@pytest.mark.parametrize("name", ["invoice-7.pdf", "credit-note-INV_2026.10-1.pdf"])
def test_invoice_names_are_unchanged(name):
    assert content_disposition(name) == f'attachment; filename="{name}"'
