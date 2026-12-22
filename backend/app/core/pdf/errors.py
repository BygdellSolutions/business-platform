"""What a PDF layer refuses, with a machine-readable code (the characters the fonts cannot draw are `fonts.UnsupportedCharacters`)."""


class PdfError(Exception):
    """Base of what the PDF layer refuses, with a machine-readable code."""

    code = "pdf_error"


class DocumentTooLarge(PdfError):
    code = "document_too_large"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message
