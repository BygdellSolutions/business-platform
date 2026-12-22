"""Draw a PdfDocument as a PDF. A presentation layer, nothing more.

Input is a `PdfDocument` (strings). The renderer has no database session and imports no domain code:
it cannot look anything up. It performs NO financial calculation: every amount printed is a stored
string passed through `format` (digit grouping, trailing-zero trimming), never a number.

Hostile text. Every stored string is run through `_markup` before ReportLab's Paragraph parses it:
the font runs are chosen per character, the text is escaped (`&`, `<`, `>`), and only markup this
module generates (a `<font name="...">` with a bundled font name and `<br/>`) reaches the parser. The
document contains no links, JavaScript, forms, attachments or external references, and ReportLab is
configured to open no URL or file named by text.

Output is deterministic for a given document, template version and library version (invariant mode: fixed
dates and ids, bundled fonts only); the service stores the first rendering and serves those exact
bytes forever, so a later library or template change never alters an old invoice.
"""

import hashlib
from datetime import date
import io
import threading
from xml.sax.saxutils import escape

import reportlab
from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.platypus import Image, KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core.pdf import fonts as font_layer
from app.core.pdf.errors import DocumentTooLarge
from app.modules.invoicing.pdf.document import PdfDocument, PdfField, PdfParty, check_bounds, iter_strings
from app.modules.invoicing.pdf.format import money, trimmed
from app.modules.invoicing.pdf.labels import decimal_separator, labels

# 2: the document's language, payment details, F-tax, delivery dates, the seller's identifiers on every page, and the
#    discount steps and service details under a line.
# 3: one layout for every language (accent header, the customer beside an "amount due" box, a coloured table head,
#    the amount due emphasised, a payment section on every invoice). What is not stored is left out, never invented.
# 4: the sender labelled From / Från, and a four-column seller footer on every page.
# 5: "Our reference" / "Vår referens" under the seller's name: who issued the invoice.
# 6: sources are called orders ("Order of {date}" / "Order {date}").
# 7: credit notes ("Kreditfaktura" / "Credit note"): the invoice they credit, the reason, negative figures, no payment
#    section. An invoice prints as in 6.
# 8: the source orders' numbers ("Order no." / "Ordernr" in the header, "Order 1001 of {date}"); invoices from
#    before order numbers print as in 7.
# 9: receipts ("Kvitto" / "Receipt") of orders paid at the counter: receipt number and date, "Amount paid", how it was
#    paid, no due date and no payment section. Invoices and credit notes print as in 8.
# 10: a receipt lists what is to be delivered later ("To be delivered later" / "Levereras senare": handed over at the
#    purchase and still to come, per line) when a counter sale was not all in stock. Everything else prints as in 9.
# 11: invoicing by delivery: a line that is part of an order line prints "Ordered 7 · Backordered 5" /
#    "Beställt 7 · Restnoterat 5" under its description. Everything else prints as in 10.
# 12: the payment reference is an OCR number (the invoice number, a length digit and a check digit) and the seller's registered
#    office ("Säte") is printed with the organization number. Everything else prints as in 11.
# 13: an invoice with a stated ground for charging no VAT prints it under the VAT breakdown ("No VAT charged because" /
#    "Ingen moms debiteras eftersom"). Everything else prints as in 12.
# 14: an invoice in another currency prints its VAT amount in SEK and the exchange rate that gave it. Everything else prints as in 13.
# 15: a service line shows the day it was performed, without the time. Everything else prints as in 14.
# 16: a credit note on an invoice in another currency prints the credited VAT in SEK and the invoice's exchange rate (as the invoice does). Everything else prints as in 15.
# 17: the seller's logo, when the invoice recorded one, at the top of the sender block. Everything else prints as in 16.
# 18: no Unit column on the line table and no unit in the "to be delivered later" note. Everything else prints as in 17.
# 19: payment reminders ("Påminnelse" / "Payment reminder"): the invoice printed again with what is owed, the fee and the
#    new date to pay by. Invoices, credit notes and receipts print as in 18.
# 20: a reminder prints no explanatory paragraph above its summary (it keeps the invoice on one page). Everything else prints as in 19.
# 21: a reminder's amounts (what was paid, what is owed, the fee) sit inside the "Att betala" box beside the customer instead of a separate
#    table, so the invoice fits on one page. Everything else prints as in 20.
# 22: no currency row in any header (every amount already carries its currency); a reminder's header has the invoice's own rows and names, its original due date and its date, then "Due date" = the new one.
# 23: the payment box's terms are the days between the printed dates: invoice date to due date, or on a reminder its date to the new due date.
# 24: a reminder's header lists the invoice's own rows (including delivery and order) first; its date and the new due date come below them.
TEMPLATE_VERSION = 24
LOGO_MAX_WIDTH = 60 * mm
LOGO_MAX_HEIGHT = 22 * mm
ACCENT = colors.HexColor("#1f4e5f")
ACCENT_LIGHT = colors.HexColor("#e8f0f2")
# Room for the footer columns (up to five lines each) above the page number.
FOOTER_HEIGHT = 26 * mm
MIN_DESCRIPTION_WIDTH = 90  # points
MAX_OUTPUT_BYTES = 64 * 1024 * 1024  # defensive: a rendering that large is a bug, not an invoice

# No URL and no file is ever fetched because of what a stored text says.
for _setting in ("trustedHosts", "trustedSchemes"):
    if hasattr(rl_config, _setting):
        setattr(rl_config, _setting, [])

_RENDER_SLOTS = threading.BoundedSemaphore(2)  # at most two renderings at once


def renderer_identity() -> str:
    """Which renderer made an artifact: library version and the exact fonts (the pinned checksum file's hash)."""
    fonts = hashlib.sha256(font_layer.CHECKSUMS.read_bytes()).hexdigest()[:12]
    return f"reportlab {reportlab.Version}; bundled Noto fonts {fonts}"


# --- text ------------------------------------------------------------------------------------------------------------------------

# kind -> (font style, size, leading, alignment (0 left, 1 centre, 2 right), colour)
KINDS = {
    "body": ("regular", 9, 12, 0, colors.black),
    "bold": ("bold", 9, 12, 0, colors.black),
    "label": ("bold", 8, 11, 0, colors.HexColor("#555555")),
    "title": ("bold", 22, 26, 2, colors.HexColor("#1f4e5f")),
    "box_label": ("bold", 8, 11, 0, colors.HexColor("#1f4e5f")),
    "due_label": ("bold", 8, 11, 2, colors.HexColor("#1f4e5f")),
    "due_value": ("bold", 16, 20, 2, colors.black),
    "due_note": ("regular", 8, 11, 2, colors.HexColor("#444444")),
    "issuer": ("bold", 12, 15, 0, colors.black),
    "cell": ("regular", 8, 10, 0, colors.black),
    "cell_right": ("regular", 8, 10, 2, colors.black),
    "cell_head": ("bold", 8, 10, 0, colors.white),
    "cell_head_right": ("bold", 8, 10, 2, colors.white),
    "cell_note": ("italic", 7, 9, 0, colors.HexColor("#444444")),
    "total_label": ("bold", 9, 12, 0, colors.black),
    "total_value": ("bold", 9, 12, 2, colors.black),
    "foot": ("regular", 7, 9, 1, colors.HexColor("#555555")),
    "foot_cell": ("regular", 7, 9, 0, colors.HexColor("#333333")),
    "from_label": ("bold", 8, 11, 0, colors.HexColor("#1f4e5f")),
}
# Figures are laid out without CJK wrapping: ReportLab's CJK mode treats a no-break space as a break opportunity,
# which would split a grouped amount ("1 062.50") between its digit groups.
NUMERIC_KINDS = {"cell_right", "cell_head_right", "total_value", "due_value"}
_STYLES: dict[str, ParagraphStyle] = {}


def _style(kind: str) -> ParagraphStyle:
    if kind not in _STYLES:
        face, size, leading, align, color = KINDS[kind]
        _STYLES[kind] = ParagraphStyle(kind, fontName=font_layer.STYLES[face][0], fontSize=size, leading=leading, alignment=align, textColor=color, wordWrap=None if kind in NUMERIC_KINDS else "CJK", splitLongWords=1)
    return _STYLES[kind]


def _markup(text: str, kind: str, fonts: font_layer.Registered) -> str:
    """Escaped Paragraph markup for `text`, with a font run per character where the primary font lacks it."""
    face = KINDS[kind][0]
    primary = font_layer.STYLES[face][0]
    parts: list[str] = []
    for font, run in font_layer.runs(text, face, fonts):
        body = escape(run).replace("\n", "<br/>")
        parts.append(body if font == primary else f'<font name="{font}">{body}</font>')
    return "".join(parts)


class _Printer:
    def __init__(self, fonts: font_layer.Registered):
        self.fonts = fonts

    def p(self, text: str, kind: str = "body") -> Paragraph:
        return Paragraph(_markup(text, kind, self.fonts), _style(kind))


def _refuse_unsupported(document: PdfDocument, fonts: font_layer.Registered) -> None:
    """Collect EVERY character that cannot be drawn correctly, so the refusal names them all."""
    problems: dict[str, str] = {}
    for text in iter_strings(document):
        font_layer.runs(text, "regular", fonts, found=problems)
    if problems:
        raise font_layer.UnsupportedCharacters(problems)


# --- layout ------------------------------------------------------------------------------------------------------------------------


def _column_width(texts: list[str], kind: str, minimum: float) -> float:
    """Wide enough for the widest printed figure, so an amount is never split across lines (layout measuring only)."""
    face, size = KINDS[kind][0], KINDS[kind][1]
    font = font_layer.STYLES[face][0]
    widest = max((stringWidth(text, font, size) for text in texts), default=0)
    return max(minimum, widest + 8)


def _used(widths: list[float]) -> float:
    used = 0.0
    for each in widths:
        used += each
    return used


def _party_flowables(printer: _Printer, party: PdfParty, name_kind: str) -> list:
    reference = [printer.p(party.reference, "bold")] if party.reference else []
    return [printer.p(party.name, name_kind), *reference, *[printer.p(line) for line in party.lines]]


def _logo_flowable(png: bytes) -> Image:
    """The logo inside a fixed box, proportions kept: a wide logo is limited by the width, a tall one by the height.
    It is part of the header's flow, so it can never overlap the seller's details."""
    reader = ImageReader(io.BytesIO(png))
    natural_width, natural_height = reader.getSize()
    scale = min(LOGO_MAX_WIDTH / natural_width, LOGO_MAX_HEIGHT / natural_height)
    return Image(io.BytesIO(png), width=natural_width * scale, height=natural_height * scale, hAlign="LEFT", mask="auto")


def _fields(printer: _Printer, fields: tuple[PdfField, ...], kind: str) -> list[Paragraph]:
    return [printer.p(f"{field.label}: {field.text}", kind) for field in fields]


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


def _build(document: PdfDocument, fonts: font_layer.Registered) -> bytes:
    printer = _Printer(fonts)
    margin = 18 * mm
    width = A4[0] - 2 * margin
    buffer = io.BytesIO()

    words = labels(document.language)
    sep = decimal_separator(document.language)
    credit = document.credit
    receipt = document.receipt
    reminder = document.reminder
    title = words["receipt"] if receipt else words["credit_note"] if credit else words["reminder"] if reminder else words["invoice"]
    due_word = words["due_date"]

    def footer(page: canvas.Canvas, number: int, total: int) -> None:
        # A standard invoice footer: the seller's details in columns under a rule, then the page number.
        if document.issuer_footer:
            columns = [[printer.p(line, "foot_cell") for line in column] for column in document.issuer_footer]
            table = Table([columns], colWidths=[width / len(columns)] * len(columns))
            table.setStyle(
                TableStyle(
                    [
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LINEABOVE", (0, 0), (-1, 0), 0.8, ACCENT),
                        ("LEFTPADDING", (0, 0), (-1, -1), 0),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            _, height = table.wrap(width, FOOTER_HEIGHT)
            table.drawOn(page, margin, 13 * mm)
        text = printer.p(words["receipt_page" if receipt else "credit_page" if credit else "reminder_page" if reminder else "page"].format(number=document.number_text, page=number, total=total), "foot")
        text.wrap(width, 10 * mm)
        text.drawOn(page, margin, 7 * mm)

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=(18 * mm + FOOTER_HEIGHT) if document.issuer_footer else 20 * mm,
        invariant=1,
        pageCompression=1,
        title=f"{title} {document.number_text}",
        author=document.issuer.name,
        subject=f"{title} {document.number_text} · {document.customer.name}",
        creator="business-platform",
    )

    story: list = []

    # Header: the issuer on the left, the invoice title and details on the right.
    if receipt:
        details = [(words["receipt_no"], document.number_text), (words["receipt_date"], receipt.paid_on)]
    elif credit:
        details = [
            (words["credit_note_no"], document.number_text),
            (words["credit_date"], document.invoice_date),
            (words["credits_invoice"], words["invoice_of"].format(number=credit.invoice_number, date=credit.invoice_date)),
        ]
    elif reminder:
        # The invoice's own rows first, as on the invoice (its due date is the original one); what the reminder adds is listed below them.
        details = [(words["invoice_no"], document.number_text), (words["invoice_date"], document.invoice_date)]
        if reminder.original_due_date is not None:
            details.append((words["original_due_date"], reminder.original_due_date))
    else:
        details = [(words["invoice_no"], document.number_text), (words["invoice_date"], document.invoice_date)]
    if document.due_date is not None and not reminder:
        details.append((due_word, document.due_date))
    if document.delivery_dates:
        details.append((words["delivery_date"], ", ".join(document.delivery_dates)))
    if document.order_numbers:
        details.append((words["order_numbers"], ", ".join(document.order_numbers)))
    if reminder:
        details += [(words["reminder_date"], reminder.sent_on), (due_word, reminder.new_due_date)]
    detail_table = Table([[printer.p(label, "label"), printer.p(value, "body")] for label, value in details], colWidths=[28 * mm, 36 * mm], hAlign="RIGHT")
    detail_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    sender = [printer.p(words["from"], "from_label"), Spacer(1, 2), *_party_flowables(printer, document.issuer, "issuer")]
    if document.logo is not None:
        sender = [_logo_flowable(document.logo), Spacer(1, 4 * mm), *sender]
    header = Table([[sender, [printer.p(title, "title"), Spacer(1, 4), detail_table]]], colWidths=[width * 0.52, width * 0.48])
    header.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LINEBELOW", (0, 0), (-1, 0), 1.5, ACCENT),
            ]
        )
    )
    story += [header, Spacer(1, 7 * mm)]

    # The customer, and beside it what is to be paid and by when (always: the stored total and due date).
    due_label = "amount_paid" if receipt else "amount_credited" if credit else "amount_to_pay" if reminder else "amount_due"
    due = [printer.p(words[due_label], "due_label"), printer.p(f"{money(reminder.total if reminder else document.gross, sep)} {document.currency}", "due_value")]
    if reminder:
        # What makes up the amount, inside this box (a separate table would not leave room for the invoice on one page): the invoice amount and
        # what was paid only when something was paid, then the fee when there is one. The total above is what is now to be paid.
        paid_something = trimmed(reminder.paid_or_credited, sep) != "0"
        owed = ([(words["invoice_amount"], reminder.invoice_amount), (words["paid_or_credited"], reminder.paid_or_credited), (words["outstanding"], reminder.outstanding)] if paid_something else [])
        if trimmed(reminder.fee, sep) != "0":
            owed += [(words["outstanding"], reminder.outstanding)] if not paid_something else []
            owed.append((words["reminder_fee"], reminder.fee))
        due += [printer.p(f"{label}: {money(value, sep)} {document.currency}", "due_note") for label, value in owed]
    if document.due_date is not None and not reminder:  # a reminder shows its pay-by date once, in the header
        due.append(printer.p(f"{due_word} {document.due_date}", "due_note"))
    if receipt:
        due.append(printer.p(words["paid_by"].format(method=receipt.method, date=receipt.paid_on), "due_note"))
    elif credit:
        due.append(printer.p(f"{words['credits_invoice']} {credit.invoice_number}", "due_note"))
    else:
        due.append(printer.p(f"{words['reference']} {document.payment_reference or document.number_text}", "due_note"))
    parties = Table(
        [[[printer.p(words["customer" if receipt else "billed_to"], "box_label"), Spacer(1, 2), *_party_flowables(printer, document.customer, "bold")], due]],
        colWidths=[width * 0.58, width * 0.42],
    )
    parties.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (1, 0), (1, 0), ACCENT_LIGHT),
                ("LEFTPADDING", (0, 0), (0, 0), 0),
                ("LEFTPADDING", (1, 0), (1, 0), 8),
                ("RIGHTPADDING", (1, 0), (1, 0), 8),
                ("TOPPADDING", (1, 0), (1, 0), 6),
                ("BOTTOMPADDING", (1, 0), (1, 0), 6),
            ]
        )
    )
    story += [parties, Spacer(1, 7 * mm)]

    if credit:
        story += [printer.p(words["reason"], "label"), printer.p(credit.reason), Spacer(1, 5 * mm)]
    if document.description:
        story += [printer.p(words["description"], "label"), printer.p(document.description), Spacer(1, 5 * mm)]

    # Reference information: the custom-field values stored per source transaction (generic label and text).
    with_fields = [source for source in document.sources if source.fields]
    if with_fields:
        story.append(printer.p(words["reference_information"], "label"))
        for source in with_fields:
            if len(document.sources) > 1:
                title = words["numbered_order_of"].format(number=source.number, date=source.date) if source.number else words["transaction_of"].format(date=source.date)
                story.append(printer.p(title, "bold"))
            story += _fields(printer, source.fields, "body")
        story.append(Spacer(1, 5 * mm))

    # Lines. Fixed minimum widths for the figure columns; each grows to fit its widest printed figure and the
    # description takes what is left (never less than MIN_DESCRIPTION_WIDTH: beyond that a figure wraps by character).
    heads = [
        (words["description"], "cell_head"),
        (words["qty"], "cell_head_right"),
        (words["unit_price"], "cell_head_right"),
        (words["vat_pct"], "cell_head_right"),
        (words["net"], "cell_head_right"),
        (words["vat"], "cell_head_right"),
        (words["gross"], "cell_head_right"),
    ]
    shown = [
        [trimmed(line.quantity, sep), money(line.unit_price, sep), trimmed(line.vat_rate, sep), money(line.net, sep), money(line.vat, sep), money(line.gross, sep)]
        for line in document.lines
    ]
    minimums = [30, 52, 34, 54, 46, 58]
    fixed = [
        _column_width([heads[i + 1][0], *[row[i] for row in shown]], "cell_right", minimums[i])
        for i in range(6)
    ]
    # The widest valid figures (a 12-digit line amount, three of them, plus price and quantity) do not fit beside a
    # readable description: shrink the figure columns together so the table always stays on the page. A figure that
    # is then wider than its column wraps by character (splitLongWords) instead of running off the page.
    room = width - MIN_DESCRIPTION_WIDTH
    if _used(fixed) > room:
        shrink = room / _used(fixed)
        fixed = [each * shrink for each in fixed]
    columns = [width - _used(fixed), *fixed]
    rows = [[printer.p(label, kind) for label, kind in heads]]
    for line, cells in zip(document.lines, shown):
        rows.append(
            [
                [printer.p(line.description, "cell"), *[printer.p(note, "cell_note") for note in line.notes], *_fields(printer, line.fields, "cell_note")],
                printer.p(cells[0], "cell_right"),
                *[printer.p(cell, "cell_right") for cell in cells[1:]],
            ]
        )
    if document.lines:
        table = LongTable(rows, colWidths=columns, repeatRows=1, splitInRow=1)
        table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("BACKGROUND", (0, 0), (-1, 0), ACCENT),
                    ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.black),
                    ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#bbbbbb")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 3),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(table)
    else:
        story.append(printer.p(words["no_lines"]))
    story.append(Spacer(1, 6 * mm))

    # The stored VAT breakdown, then the stored totals: once, after the last line.
    closing: list = []
    if document.vat_rows:
        breakdown = [[printer.p(words["vat_rate_pct"], "cell_head_right"), printer.p(words["net"], "cell_head_right"), printer.p(words["vat"], "cell_head_right")]]
        breakdown += [[printer.p(trimmed(row.rate, sep), "cell_right"), printer.p(money(row.net, sep), "cell_right"), printer.p(money(row.vat, sep), "cell_right")] for row in document.vat_rows]
        vat_widths = [
            _column_width([trimmed(row.rate, sep) for row in document.vat_rows], "cell_right", 60),
            _column_width([money(row.net, sep) for row in document.vat_rows], "cell_right", 80),
            _column_width([money(row.vat, sep) for row in document.vat_rows], "cell_right", 70),
        ]
        vat_table = Table(breakdown, colWidths=vat_widths, hAlign="RIGHT")
        vat_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), ACCENT), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
        closing += [vat_table, Spacer(1, 2 * mm)]
        if document.vat_exemption_reason:
            closing += [printer.p(f"{words['vat_exemption']}: {document.vat_exemption_reason}", "due_note")]
        closing += [Spacer(1, 4 * mm)]
        if document.vat_sek is not None and document.vat_rate_used is not None:
            note = words["vat_in_sek"].format(rate=trimmed(document.vat_rate_used, sep), currency=document.currency)
            closing += [printer.p(f"{note}: {money(document.vat_sek, sep)}", "due_note"), Spacer(1, 4 * mm)]
    totals = Table(
        [
            [printer.p(words["net_total"].format(currency=document.currency), "total_label"), printer.p(money(document.net, sep), "total_value")],
            [printer.p(words["vat_total"].format(currency=document.currency), "total_label"), printer.p(money(document.vat, sep), "total_value")],
            [printer.p(words["credit_gross_total" if credit else "gross_total"].format(currency=document.currency), "total_label"), printer.p(money(document.gross, sep), "total_value")],
        ],
        colWidths=[110, _column_width([money(document.net, sep), money(document.vat, sep), money(document.gross, sep)], "total_value", 80)],
        hAlign="RIGHT",
    )
    totals.setStyle(
        TableStyle(
            [
                ("LINEABOVE", (0, 2), (-1, 2), 1.2, ACCENT),
                ("BACKGROUND", (0, 2), (-1, 2), ACCENT_LIGHT),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    closing.append(totals)
    story.append(KeepTogether(closing))

    # How to pay, on every invoice: the reference (the invoice number) and due date always, then whatever the issuer
    # snapshot stores (bankgiro, plusgiro, IBAN, BIC, terms). Nothing that is not stored is printed.
    if receipt and receipt.later:
        # Paid in full but not all handed over: the customer has in writing what is still owed to them.
        rows_later = [[printer.p(entry.description, "bold"), printer.p(words["to_deliver_row"].format(
            handed_over=trimmed(entry.handed_over, sep), ordered=trimmed(entry.ordered, sep), later=trimmed(entry.later, sep)), "body")]
            for entry in receipt.later]
        later_table = Table(rows_later, colWidths=[width * 0.4, width * 0.6 - 16])
        later_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        box = Table([[printer.p(words["to_deliver"], "box_label")], [printer.p(words["to_deliver_note"], "body")], [later_table]], colWidths=[width - 16])
        box.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, ACCENT), ("LEFTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
        story += [Spacer(1, 6 * mm), KeepTogether([box])]
    if credit or receipt:
        # A credit note asks for no payment (what is to be paid back is settled on the invoice); a receipt is paid.
        doc.build(story, canvasmaker=_numbered_canvas(footer))
        return _checked(buffer.getvalue())
    payment = document.payment
    rows: list[tuple[str, str]] = [(words["reference"], document.payment_reference or document.number_text)]
    if document.due_date is not None:
        rows.append((due_word, document.due_date))
    if payment is not None:
        rows += [(words[key], value) for key, value in (("bankgiro", payment.bankgiro), ("plusgiro", payment.plusgiro), ("iban", payment.iban), ("bic", payment.bic)) if value]
        if document.due_date is not None and (reminder or payment.terms_days is not None):  # the days between the dates printed here, so the terms never contradict the due date; an invoice states terms only when the organization uses them
            start = reminder.sent_on if reminder else document.invoice_date
            days = (date.fromisoformat(document.due_date) - date.fromisoformat(start)).days
            rows.append((words["terms"], words["terms_days"].format(days=days)))
        elif payment.terms_days is not None:  # no due date recorded (older invoices): the setting that was stored
            rows.append((words["terms"], words["terms_days"].format(days=payment.terms_days)))
    pay_table = Table([[printer.p(label, "label"), printer.p(value, "body")] for label, value in rows], colWidths=[36 * mm, width - 36 * mm - 16])
    pay_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BOX", (0, 0), (-1, -1), 0.6, ACCENT),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story.append(KeepTogether([Spacer(1, 8 * mm), printer.p(words["payment"], "box_label"), Spacer(1, 2), pay_table]))

    doc.build(story, canvasmaker=_numbered_canvas(footer))
    return _checked(buffer.getvalue())


def _checked(data: bytes) -> bytes:
    if len(data) > MAX_OUTPUT_BYTES:
        raise DocumentTooLarge("The rendered PDF would be larger than the service allows.")
    return data


def render_pdf(document: PdfDocument) -> bytes:
    """The PDF of `document`. Raises DocumentTooLarge or UnsupportedCharacters; never returns a document with a missing-glyph box."""
    check_bounds(document)
    fonts = font_layer.load()
    _refuse_unsupported(document, fonts)
    with _RENDER_SLOTS:
        return _build(document, fonts)
