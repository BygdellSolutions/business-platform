"""The PDF of a finalized journal entry: what it prints, who may get it, that a draft has none, and that marks land where they were drawn."""

import base64
import io
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from app.models import Role
from app.modules.equine import journal_pdf
from tests.factories import add_member, make_customer, make_horse, make_org, make_user
from tests.pdf_support import page_texts, pdf_text, reader

LEFT = {"id": "11111111-1111-4111-8111-111111111111", "number": 1, "side": "left", "tool": "o", "points": [[0.39, 0.48]]}
RIGHT = {"id": "22222222-2222-4222-8222-222222222222", "number": 2, "side": "right", "tool": "arrow", "points": [[0.25, 0.5], [0.75, 0.5]]}


def _person(db: Session, org, role: Role, name: str):
    user = make_user(db, name=name)
    add_member(db, org, user, role)
    return {"X-Dev-User-Email": user.email}


def _world(db: Session, **org_fields):
    org_fields.setdefault("document_language", "en")
    org = make_org(db, name="Fredrik Horse Therapy", timezone="Europe/Stockholm", **org_fields)
    horse = make_horse(db, org, "Kalle", owner=make_customer(db, org, "Anna Andersson"))
    people = {role.value: _person(db, org, role, f"{role.value.title()} Person") for role in Role}
    return org, horse, people


def _url(horse, entry, tail=""):
    return f"/api/horses/{horse.id}/journal/{entry['id']}{tail}"


def _entry(client: TestClient, horse, headers, *, final: bool = True, **body):
    created = client.post(f"/api/horses/{horse.id}/journal", json=body, headers=headers)
    assert created.status_code == 201, created.text
    entry = created.json()
    if final:
        done = client.post(_url(horse, entry, "/finalize"), headers={**headers, "If-Match": f'"{entry["version"]}"'})
        assert done.status_code == 200, done.text
        entry = done.json()
    return entry


@pytest.fixture
def world(db_session: Session):
    return _world(db_session)


def test_a_finalized_entry_downloads_as_a_pdf_with_everything_on_it(client: TestClient, world):
    _, horse, people = world
    entry = _entry(client, horse, people["owner"], body="Stiff left shoulder.\nRelaxed after treatment.", marks=[LEFT, RIGHT], follow_up_on="2027-01-15", visit_at="2026-12-20T23:30:00Z")
    assert client.post(_url(horse, entry, "/corrections"), json={"body": "Also checked the hind leg."}, headers=people["owner"]).status_code == 201

    response = client.get(_url(horse, entry, "/pdf"), headers=people["employee"])  # any journal role may download
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf" and response.content.startswith(b"%PDF")
    assert response.headers["content-disposition"] == f'attachment; filename="Journal entry no. {entry["number"]} - Kalle.pdf"'
    assert response.headers["cache-control"] == "private, no-store"
    text = pdf_text(response.content)
    for expected in ("Fredrik Horse Therapy", "Kalle", "Anna Andersson", "Owner Person", "Stiff left shoulder.", "Relaxed after treatment.", "2027-01-15", "Also checked the hind leg."):
        assert expected in text, expected
    assert "2026-12-21" in text and "2026-12-20" not in text and "00:30" not in text  # the visit's DATE only, the day in the organization's time zone (23:30 UTC is already the 21st in Stockholm)
    assert "Left side" in text and "Right side" in text
    assert "1. O" in text and "2. Arrow" in text  # no coordinates, as in the browser's list
    assert "across" not in text
    assert "Finalized by Owner Person on" in text and "Corrections" in text


def test_the_pdf_follows_the_organizations_document_language(client: TestClient, db_session: Session):
    _, horse, people = _world(db_session, document_language="sv")
    entry = _entry(client, horse, people["owner"], body="Stel i vänster bog.", marks=[LEFT])
    text = pdf_text(client.get(_url(horse, entry, "/pdf"), headers=people["owner"]).content)
    assert "Journalanteckning nr" in text and "Vänster sida" in text and "Slutförd av" in text


def test_both_pictures_are_always_drawn_and_a_side_without_marks_says_so(client: TestClient, world):
    _, horse, people = world
    one_side = pdf_text(client.get(_url(horse, _entry(client, horse, people["owner"], body="x", marks=[LEFT]), "/pdf"), headers=people["owner"]).content)
    assert "Left side" in one_side and "Right side" in one_side and "Marks: none" in one_side and "Marks:\n1. O" in one_side
    text_only = pdf_text(client.get(_url(horse, _entry(client, horse, people["owner"], body="Only words."), "/pdf"), headers=people["owner"]).content)
    assert "Left side" in text_only and "Right side" in text_only and text_only.count("Marks: none") == 2 and "Only words." in text_only


def test_long_text_paginates_and_is_never_cut(client: TestClient, world):
    _, horse, people = world
    body = "\n".join(f"Line {number}: the horse moved well on the circle." for number in range(1, 350))
    entry = _entry(client, horse, people["owner"], body=body)
    pages = page_texts(client.get(_url(horse, entry, "/pdf"), headers=people["owner"]).content)
    text = "\n".join(pages)
    assert len(pages) > 1 and "Line 1:" in text and "Line 349:" in text
    assert "page 2 of" in pages[1]


def test_the_pdf_prints_the_organizations_current_logo_and_never_another_ones(client: TestClient, db_session: Session, world):
    org, horse, people = world
    entry = _entry(client, horse, people["owner"], body="x")

    def logos() -> list:  # the horse pictures are on the page too; the logo is the one that is not them
        images = reader(client.get(_url(horse, entry, "/pdf"), headers=people["owner"]).content).pages[0].images
        return [image.image.convert("RGB").getpixel((1, 1)) for image in images if image.image.size == (300, 100)]

    def upload(headers, color) -> None:
        out = io.BytesIO()
        Image.new("RGB", (300, 100), color).save(out, format="PNG")
        assert client.post("/api/organization/logo", json={"data_base64": base64.b64encode(out.getvalue()).decode()}, headers=headers).status_code == 200

    assert logos() == []  # no logo yet
    upload(people["owner"], (200, 0, 0))
    assert logos() == [(200, 0, 0)]
    other = _person(db_session, make_org(db_session, name="Other Org"), Role.OWNER, "Outsider")
    upload(other, (0, 0, 200))
    assert logos() == [(200, 0, 0)]  # another organization's logo never reaches this PDF


def test_every_mark_is_on_its_own_line_with_its_note_after_the_number(client: TestClient, world):
    _, horse, people = world
    marks = [{**LEFT, "note": "  Sore, warm to the touch  "}, {**LEFT, "id": "33333333-3333-4333-8333-333333333333", "number": 3, "tool": "x", "points": [[0.5, 0.5]]}, {**RIGHT, "note": "   "}]
    entry = _entry(client, horse, people["owner"], body="x", marks=marks)
    assert [mark["note"] for mark in entry["marks"]] == ["Sore, warm to the touch", None, None]  # trimmed; blank is no note
    text = pdf_text(client.get(_url(horse, entry, "/pdf"), headers=people["owner"]).content)
    assert "1. O: Sore, warm to the touch\n2. X\n" in text  # one line each, numbered by their place; a mark without a note prints as before
    assert "3. Arrow\n" in text and "3. Arrow:" not in text


def test_a_note_is_short_and_must_be_drawable(client: TestClient, world):
    _, horse, people = world
    too_long = client.post(f"/api/horses/{horse.id}/journal", json={"body": "x", "marks": [{**LEFT, "note": "a" * 201}]}, headers=people["owner"])
    assert too_long.status_code == 422
    entry = _entry(client, horse, people["owner"], body="x", marks=[{**LEFT, "note": "مرحبا"}])
    response = client.get(_url(horse, entry, "/pdf"), headers=people["owner"])
    assert response.status_code == 422 and response.json()["detail"]["code"] == "unsupported_characters"  # a note is refused like any other text


def test_a_draft_has_no_pdf(client: TestClient, world):
    _, horse, people = world
    draft = _entry(client, horse, people["owner"], final=False, body="Not finished.")
    response = client.get(_url(horse, draft, "/pdf"), headers=people["owner"])
    assert response.status_code == 409 and response.json()["detail"]["code"] == "journal_entry_not_final"


@pytest.mark.parametrize("role", ["accountant", "viewer"])
def test_roles_without_the_journal_get_nothing(client: TestClient, world, role):
    _, horse, people = world
    entry = _entry(client, horse, people["owner"], body="Private.")
    assert client.get(_url(horse, entry, "/pdf"), headers=people[role]).status_code == 403


def test_another_organization_and_a_wrong_horse_see_nothing(client: TestClient, db_session: Session, world):
    _, horse, people = world
    entry = _entry(client, horse, people["owner"], body="Anna's horse only.", marks=[LEFT])
    other_org = make_org(db_session, name="Other Org")
    outsider = _person(db_session, other_org, Role.OWNER, "Outsider")
    other_horse = make_horse(db_session, other_org, "Kalle", owner=make_customer(db_session, other_org, "Anna Andersson"))
    assert client.get(_url(horse, entry, "/pdf"), headers=outsider).status_code == 404  # the same answer as for an id that does not exist
    assert client.get(_url(other_horse, entry, "/pdf"), headers=outsider).status_code == 404
    mine = _person(db_session, world[0], Role.OWNER, "Another Owner")
    assert client.get(f"/api/horses/{other_horse.id}/journal/{entry['id']}/pdf", headers=mine).status_code == 404  # a horse of another organization
    assert client.get(f"/api/horses/{uuid.uuid4()}/journal/{entry['id']}/pdf", headers=mine).status_code == 404  # a horse that is not this entry's


def test_characters_the_renderer_cannot_draw_are_refused_clearly(client: TestClient, world):
    _, horse, people = world
    entry = _entry(client, horse, people["owner"], body="مرحبا")
    response = client.get(_url(horse, entry, "/pdf"), headers=people["owner"])
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsupported_characters" and "entry" in response.json()["detail"]["message"]


def test_an_entry_drawn_on_an_illustration_without_a_picture_is_refused(monkeypatch, client: TestClient, world):
    _, horse, people = world
    entry = _entry(client, horse, people["owner"], body="x", marks=[LEFT])
    monkeypatch.setattr(journal_pdf, "PICTURES", {})
    response = client.get(_url(horse, entry, "/pdf"), headers=people["owner"])
    assert response.status_code == 422 and response.json()["detail"]["code"] == "diagram_unavailable"


# --- where the marks land ----------------------------------------------------------------------------------------------------------


class _Recorder:
    """Stands in for the PDF canvas and remembers what was drawn."""

    def __init__(self):
        self.calls: list[tuple] = []

    def beginPath(self):
        return _Recorder()

    def __getattr__(self, name):
        return lambda *args, **kwargs: self.calls.append((name, args))


def _drawn(side: str, mark: journal_pdf.PdfMark):
    picture = journal_pdf.Picture("horse-v2.png", 1000, 711, side, [mark], journal_pdf._Printer(journal_pdf.font_layer.load()))
    picture.canv = _Recorder()
    picture.draw()
    return picture, picture.canv.calls


def test_a_mark_is_placed_at_its_fraction_of_the_picture_measured_from_the_top_left_on_both_sides():
    mark = journal_pdf.PdfMark(number=1, side="left", tool="o", points=((0.39, 0.48),))
    for side in ("left", "right"):  # the right side mirrors the picture, never the marks
        picture, calls = _drawn(side, mark)
        circles = [args for name, args in calls if name == "circle"]
        x, y, radius = circles[0]
        assert (x, y) == pytest.approx((0.39 * picture.width, picture.height - 0.48 * picture.height))
        assert radius == pytest.approx(9 * picture.width / 400)
    mirrored = [args for name, args in _drawn("right", mark)[1] if name == "scale"]
    assert mirrored == [(-1, 1)]
    assert not [args for name, args in _drawn("left", mark)[1] if name == "scale"]


def test_a_mark_is_thin_unless_it_is_thick_whatever_was_drawn_before_it():
    class Pen(_Recorder):
        width = None

        def setLineWidth(self, width):
            self.width = width

        def line(self, *args):
            self.calls.append(("line", self.width))

    marks = [journal_pdf.PdfMark(number=n, side="left", tool="x", points=((0.2 * n, 0.5),), thick=n == 2) for n in (1, 2, 3)]
    picture = journal_pdf.Picture("horse-v2.png", 1000, 711, "left", marks, journal_pdf._Printer(journal_pdf.font_layer.load()))
    picture.canv = Pen()
    picture.draw()
    widths = [width for name, width in picture.canv.calls if name == "line"]
    k = picture.width / 400
    # a cross is two strokes: thin, thick, thin; the badge of one mark must not change the stroke of the next
    assert len(widths) == 6 and widths == pytest.approx([1.5 * k, 1.5 * k, 3 * k, 3 * k, 1.5 * k, 1.5 * k])


def test_a_line_runs_between_its_two_points_and_an_arrow_ends_in_a_head():
    line = journal_pdf.PdfMark(number=1, side="left", tool="line", points=((0.25, 0.5), (0.75, 0.5)))
    picture, calls = _drawn("left", line)
    x1, y1, x2, y2 = [args for name, args in calls if name == "line"][0]
    assert (x1, x2) == pytest.approx((0.25 * picture.width, 0.75 * picture.width)) and y1 == y2 == pytest.approx(picture.height / 2)
    assert not [name for name, _ in calls if name == "drawPath"]
    assert [name for name, _ in _drawn("left", journal_pdf.PdfMark(1, "left", "arrow", line.points))[1] if name == "drawPath"] == ["drawPath"]
