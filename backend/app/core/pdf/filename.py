"""The download filename, derived from the stored invoice number text and nothing else.

It is built independently of the document's content: only ASCII letters, digits, dot, underscore and
hyphen survive, the length is bounded, and nothing else about the invoice (customer, organization,
description) is ever part of it. The result is safe inside a quoted Content-Disposition value.
"""

import re
import unicodedata

MAX_STEM = 60
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(number_text: str | None, kind: str = "invoice") -> str:
    stem = _UNSAFE.sub("_", number_text or "").strip("._-")[:MAX_STEM].strip("._-")
    return f"{kind}-{stem}.pdf" if stem else f"{kind}.pdf"


_ALLOWED_PUNCTUATION = " ._,()-"
_MAX_READABLE_STEM = 100


def _percent_encoded(text: str) -> str:
    return "".join(c if c.isascii() and c.isalnum() or c in "._-" else "".join(f"%{b:02X}" for b in c.encode()) for c in text)


def display_filename(stem: str) -> str:
    """A readable download name ("Journal entry no. 2 - Blixten.pdf"): letters and digits of any language, never a path or a control character."""
    kept = "".join(c if unicodedata.category(c)[0] in "LN" or c in _ALLOWED_PUNCTUATION else " " for c in unicodedata.normalize("NFC", stem))
    kept = re.sub(r"\s+", " ", kept).strip(" ._-")[:_MAX_READABLE_STEM].strip(" ._-")
    return f"{kept or 'document'}.pdf"


def content_disposition(filename: str) -> str:
    """Quoted ASCII name for every client, plus the UTF-8 name (RFC 5987) when the real name has letters ASCII lacks (å, ä, ö ...)."""
    ascii_name = re.sub(r"[^A-Za-z0-9 ._,()-]", "_", "".join(c for c in unicodedata.normalize("NFKD", filename) if not unicodedata.combining(c)))
    header = f'attachment; filename="{ascii_name}"'
    return header if ascii_name == filename else f"{header}; filename*=UTF-8''{_percent_encoded(filename)}"
