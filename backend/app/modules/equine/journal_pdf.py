"""The PDF of one finalized journal entry: who and when, the horse with its numbered marks, the notes and the dated corrections.

Made fresh on every request from the stored entry (nothing is stored): an entry is frozen when finalized, and a correction added
later shows on the next PDF. Like the invoice renderer, this layer has no database session and draws only the strings it is given.
It uses the platform's bundled PDF fonts (`app/core/pdf`), so an unsupported character is refused (never drawn as a box) and long text paginates.

The horse is the bundled engraving as a PNG (`assets/horse-v2.png`, made from `frontend/public/diagrams/horse-v2.svg`, see
`assets/README.md`); the marks are drawn over it as vectors with the same geometry as the browser's `DiagramCanvas.tsx`: a mark is a
fraction of the picture, and the right side is the same picture mirrored while its marks keep their own coordinates.
"""

import io
import math
import threading
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Flowable, Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core.pdf import fonts as font_layer
from app.core.pdf.errors import DocumentTooLarge

# 1: the first layout.
TEMPLATE_VERSION = 1
ASSETS = Path(__file__).resolve().parent / "assets"
# The picture of each illustration version (marks are fractions of its drawing box, `width` x `height` in the browser's units). A
# version without a picture here is refused, never drawn on another picture, so a mark never lands in the wrong place.
PICTURES = {2: ("horse-v2.png", 1000, 711)}
PICTURE_WIDTH = A4[0] - 2 * 18 * mm - 12  # the full text width (18 mm margins, the frame's 6 pt padding each side): as large as the page allows, one side per page
MAX_TEXT_CHARACTERS = 2_000_000  # defensive: the entry text and every correction together
MAX_CORRECTIONS = 1_000
# Corrections may use half the text budget: the entry's own text, mark notes and author names stay far below the other half.
MAX_CORRECTION_CHARACTERS = MAX_TEXT_CHARACTERS // 2
LOGO_MAX_WIDTH = 60 * mm
LOGO_MAX_HEIGHT = 22 * mm
ACCENT = colors.HexColor("#1f4e5f")
MARK_COLOR = colors.HexColor("#c0392b")

LABELS = {
    "en": {
        "title": "Journal entry no. {number}", "horse": "Horse", "owner": "Owner", "visit": "Visit", "practitioner": "Practitioner", "follow_up": "Follow-up",
        "left": "Left side", "right": "Right side", "marks": "Marks", "no_marks": "none", "notes": "Notes", "corrections": "Corrections", "finalized": "Finalized by {name} on {date}",
        "page": "Journal entry no. {number} · {horse} · page {page} of {total}", "arrow": "Arrow", "line": "Line", "x": "X", "o": "O",
    },
    "sv": {
        "title": "Journalanteckning nr {number}", "horse": "Häst", "owner": "Ägare", "visit": "Besök", "practitioner": "Behandlare", "follow_up": "Uppföljning",
        "left": "Vänster sida", "right": "Höger sida", "marks": "Markeringar", "no_marks": "inga", "notes": "Anteckningar", "corrections": "Rättelser", "finalized": "Slutförd av {name} den {date}",
        "page": "Journalanteckning nr {number} · {horse} · sida {page} av {total}", "arrow": "Pil", "line": "Linje", "x": "X", "o": "O",
    },
}


@dataclass(frozen=True)
class PdfMark:
    number: int
    side: str  # "left" or "right"
    tool: str  # "line", "arrow", "x" or "o"
    points: tuple[tuple[float, float], ...]  # fractions of the picture
    note: str | None = None  # the writer's few words about this mark, printed after its number
    thick: bool = False  # a thick stroke instead of the thin one


@dataclass(frozen=True)
class PdfCorrection:
    date: str
    author: str
    body: str


@dataclass(frozen=True)
class JournalPdfDocument:
    language: str  # "sv" or "en"; anything else prints as English
    organization_name: str
    number: int
    horse_name: str
    owner_name: str
    visit: str  # the visit's date, already formatted, in the organization's time zone
    practitioner: str
    follow_up_on: str | None
    body: str
    diagram_version: int
    marks: tuple[PdfMark, ...]
    finalized_by: str
    finalized_on: str
    corrections: tuple[PdfCorrection, ...]
    logo: bytes | None = None  # the organization's current logo (a PNG the logo layer validated); a journal PDF is made live, so not a snapshot


class NoPicture(Exception):
    """The entry was drawn on an illustration this build has no picture for."""

    code = "diagram_unavailable"
    message = "This entry was drawn on a horse illustration the PDF cannot draw, so no PDF was created."


def _strings(document: JournalPdfDocument):
    yield from (document.organization_name, document.horse_name, document.owner_name, document.visit, document.practitioner, document.body, document.finalized_by)
    yield from (document.follow_up_on or "",)
    yield from (mark.note or "" for mark in document.marks)
    for correction in document.corrections:
        yield from (correction.author, correction.body)


def _check_bounds(document: JournalPdfDocument) -> None:
    if len(document.corrections) > MAX_CORRECTIONS or sum(len(text) for text in _strings(document)) > MAX_TEXT_CHARACTERS:
        raise DocumentTooLarge("This entry is larger than the PDF can hold.")
    if document.diagram_version not in PICTURES:
        raise NoPicture


# --- text ------------------------------------------------------------------------------------------------------------------------

# kind -> (font style, size, leading, colour)
KINDS = {
    "body": ("regular", 10, 14, colors.black),
    "label": ("bold", 9, 12, colors.HexColor("#555555")),
    "heading": ("bold", 12, 16, ACCENT),
    "title": ("bold", 20, 24, ACCENT),
    "org": ("bold", 11, 14, colors.black),
    "foot": ("regular", 8, 10, colors.HexColor("#555555")),
    "small": ("regular", 9, 12, colors.HexColor("#333333")),
}
_STYLES: dict[str, ParagraphStyle] = {}


def _style(kind: str) -> ParagraphStyle:
    if kind not in _STYLES:
        face, size, leading, color = KINDS[kind]
        _STYLES[kind] = ParagraphStyle(kind, fontName=font_layer.STYLES[face][0], fontSize=size, leading=leading, textColor=color, wordWrap="CJK", splitLongWords=1, keepWithNext=kind == "heading", spaceAfter=6 if kind == "heading" else 0)  # a heading never ends a page
    return _STYLES[kind]


class _Printer:
    def __init__(self, fonts: font_layer.Registered):
        self.fonts = fonts

    def p(self, text: str, kind: str = "body") -> Paragraph:
        """A paragraph of escaped text with a font run per character where the primary font lacks it (only markup made here reaches ReportLab)."""
        face = KINDS[kind][0]
        primary = font_layer.STYLES[face][0]
        parts = []
        for font, run in font_layer.runs(text, face, self.fonts):
            body = escape(run).replace("\n", "<br/>")
            parts.append(body if font == primary else f'<font name="{font}">{body}</font>')
        return Paragraph("".join(parts), _style(kind))


def _logo_flowable(png: bytes) -> Image:
    """The logo in the same box as on the invoice (60 x 22 mm), proportions kept."""
    natural_width, natural_height = ImageReader(io.BytesIO(png)).getSize()
    scale = min(LOGO_MAX_WIDTH / natural_width, LOGO_MAX_HEIGHT / natural_height)
    return Image(io.BytesIO(png), width=natural_width * scale, height=natural_height * scale, hAlign="LEFT", mask="auto")


# --- the picture with its marks ------------------------------------------------------------------------------------------------


class Picture(Flowable):
    """One side of the horse with its marks, sized like the browser draws them: every length is a multiple of k, a 400th of the picture's width."""

    def __init__(self, filename: str, box_width: int, box_height: int, side: str, marks: list[PdfMark], printer: _Printer):
        super().__init__()
        self.filename, self.side, self.marks, self.printer = filename, side, marks, printer
        self.width = PICTURE_WIDTH
        self.height = PICTURE_WIDTH * box_height / box_width

    def wrap(self, available_width, available_height):
        return self.width, self.height

    def draw(self):
        page = self.canv
        page.saveState()
        if self.side == "right":  # the same picture mirrored; the marks below keep their coordinates
            page.translate(self.width, 0)
            page.scale(-1, 1)
        page.drawImage(ImageReader(str(ASSETS / self.filename)), 0, 0, self.width, self.height)
        page.restoreState()
        page.setStrokeColor(colors.HexColor("#cccccc"))
        page.setLineWidth(0.5)
        page.rect(0, 0, self.width, self.height)
        k = self.width / 400  # the browser's unit: a 400th of the picture's width
        point = lambda x, y: (x * self.width, self.height - y * self.height)  # noqa: E731 - fractions from the top left to points from the bottom left
        page.setStrokeColor(MARK_COLOR)
        page.setLineCap(1)
        page.setLineJoin(1)
        for mark in self.marks:
            page.setLineWidth((3 if mark.thick else 1.5) * k)  # thin unless the mark is thick; set per mark so that the badge's outline never changes it; same as DiagramCanvas.tsx
            (x1, y1) = point(*mark.points[0])
            size = 9 * k
            if mark.tool in ("line", "arrow"):
                x2, y2 = point(*mark.points[1])
                page.line(x1, y1, x2, y2)
                if mark.tool == "arrow":
                    angle = math.atan2(y2 - y1, x2 - x1)
                    wings = [(x2 - 14 * k * math.cos(angle + turn), y2 - 14 * k * math.sin(angle + turn)) for turn in (math.pi / 7, -math.pi / 7)]
                    path = page.beginPath()
                    path.moveTo(*wings[0])
                    path.lineTo(x2, y2)
                    path.lineTo(*wings[1])
                    page.drawPath(path, stroke=1, fill=0)
            elif mark.tool == "x":
                page.line(x1 - size, y1 - size, x1 + size, y1 + size)
                page.line(x1 - size, y1 + size, x1 + size, y1 - size)
            else:
                page.circle(x1, y1, size, stroke=1, fill=0)
            self._badge(mark, k)

    def _badge(self, mark: PdfMark, k: float) -> None:
        """The mark's number in a small round badge: beside a symbol, or beyond the start of a line, as in the browser."""
        page = self.canv
        a = mark.points[0]
        ax, ay = a[0] * self.width, self.height - a[1] * self.height
        if len(mark.points) == 1:
            bx, by = ax + 15 * k, ay + 15 * k  # up and to the right (the PDF's y axis points up)
        else:
            b = mark.points[1]
            dx, dy = ax - b[0] * self.width, ay - (self.height - b[1] * self.height)
            away = math.hypot(dx, dy) or 1
            bx, by = ax + dx / away * 14 * k, ay + dy / away * 14 * k
        page.setFillColor(colors.white)
        page.setLineWidth(1.5 * k)
        page.circle(bx, by, 9 * k, stroke=1, fill=1)
        page.setFillColor(MARK_COLOR)
        page.setFont(font_layer.STYLES["bold"][0], 11 * k)
        page.drawCentredString(bx, by - 11 * k * 0.35, str(mark.number))


# --- the document ------------------------------------------------------------------------------------------------------------------


def _numbered_canvas(footer):
    class Numbered(canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages: list[dict] = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                footer(self, self._pageNumber, total)
                super().showPage()
            super().save()

    return Numbered


_RENDER_SLOTS = threading.BoundedSemaphore(2)  # at most two renderings at once


def _refuse_unsupported(document: JournalPdfDocument, fonts: font_layer.Registered) -> None:
    """Collect EVERY character that cannot be drawn correctly, so the refusal names them all."""
    problems: dict[str, str] = {}
    for text in _strings(document):
        font_layer.runs(text, "regular", fonts, found=problems)
    if problems:
        raise font_layer.UnsupportedCharacters(problems)


def _build(document: JournalPdfDocument, fonts: font_layer.Registered) -> bytes:
    printer = _Printer(fonts)
    words = LABELS["sv" if document.language == "sv" else "en"]
    margin = 18 * mm
    width = A4[0] - 2 * margin  # the page's text width; the frame keeps 6 pt of padding on each side of it, which flowables fit inside
    inner = width - 12
    title = words["title"].format(number=document.number)
    buffer = io.BytesIO()

    def footer(page: canvas.Canvas, number: int, total: int) -> None:
        text = printer.p(words["page"].format(number=document.number, horse=document.horse_name, page=number, total=total), "foot")
        text.wrap(width, 10 * mm)
        text.drawOn(page, margin + 6, 10 * mm)

    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=20 * mm,
        invariant=1, pageCompression=1, title=f"{title} · {document.horse_name}", author=document.organization_name, subject=title, creator="business-platform",
    )
    story: list = [printer.p(document.organization_name, "org"), Spacer(1, 2 * mm), printer.p(title, "title"), Spacer(1, 5 * mm)]
    if document.logo:
        story = [_logo_flowable(document.logo), Spacer(1, 4 * mm), *story]

    facts = [(words["horse"], document.horse_name), (words["owner"], document.owner_name), (words["visit"], document.visit), (words["practitioner"], document.practitioner)]
    if document.follow_up_on:
        facts.append((words["follow_up"], document.follow_up_on))
    table = Table([[printer.p(label, "label"), printer.p(value)] for label, value in facts], colWidths=[32 * mm, inner - 32 * mm])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#dddddd")), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    story += [table, Spacer(1, 6 * mm)]

    # Both sides are always drawn, as in the journal itself (owner decision 2026-12-22), a side without marks saying so.
    filename, box_width, box_height = PICTURES[document.diagram_version]
    for side in ("left", "right"):
        here = [mark for mark in document.marks if mark.side == side]
        # One line per mark, as in the journal's own list: "1. X", and "1. X: sore, warm to the touch" when it has a note.
        listed = [printer.p(f"{mark.number}. {words[mark.tool]}" + (f": {mark.note}" if mark.note else ""), "small") for mark in sorted(here, key=lambda mark: mark.number)]
        summary = [printer.p(f"{words['marks']}: {words['no_marks']}", "small")] if not listed else [printer.p(f"{words['marks']}:", "label"), *listed]
        story.append(KeepTogether([printer.p(words[side], "heading"), Picture(filename, box_width, box_height, side, here, printer), Spacer(1, 1.5 * mm), *summary, Spacer(1, 6 * mm)]))

    if document.body.strip():
        story += [printer.p(words["notes"], "heading"), printer.p(document.body.strip()), Spacer(1, 6 * mm)]
    if document.corrections:
        story.append(printer.p(words["corrections"], "heading"))
        for correction in document.corrections:
            story += [KeepTogether([printer.p(f"{correction.date} · {correction.author}", "label"), printer.p(correction.body)]), Spacer(1, 3 * mm)]
    story += [Spacer(1, 3 * mm), printer.p(words["finalized"].format(name=document.finalized_by, date=document.finalized_on), "small")]

    doc.build(story, canvasmaker=_numbered_canvas(footer))
    return buffer.getvalue()


def render_pdf(document: JournalPdfDocument) -> bytes:
    """The PDF of `document`. Raises DocumentTooLarge, NoPicture or UnsupportedCharacters; never draws a missing-glyph box."""
    _check_bounds(document)
    fonts = font_layer.load()
    _refuse_unsupported(document, fonts)
    with _RENDER_SLOTS:
        return _build(document, fonts)
