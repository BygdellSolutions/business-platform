"""An entry's number is its number for ITS HORSE (the first entry for a horse is no. 1), not the organization-wide record number."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.equine.models import HorseJournalEntry
from tests.factories import make_horse
from tests.test_journal_pdf import _entry, _url, _world
from tests.pdf_support import pdf_text


def test_each_horse_counts_its_own_entries_and_the_pdf_says_so(client: TestClient, db_session: Session):
    org, kalle, people = _world(db_session)
    pelle = make_horse(db_session, org, "Pelle")
    owner = people["owner"]
    kalle_1, kalle_2 = _entry(client, kalle, owner, body="a"), _entry(client, kalle, owner, body="b")
    pelle_1 = _entry(client, pelle, owner, body="c")

    assert (kalle_1["number"], kalle_2["number"], pelle_1["number"]) == (1, 2, 1)  # Pelle's first is no. 1 although it is the organization's third
    record_numbers = {str(e.id): e.number for e in db_session.scalars(select(HorseJournalEntry))}
    assert record_numbers[pelle_1["id"]] == 3  # the record number is still handed out, and is not what is shown
    response = client.get(_url(pelle, pelle_1, "/pdf"), headers=owner)
    assert response.headers["content-disposition"] == 'attachment; filename="Journal entry no. 1 - Pelle.pdf"'
    assert "Journal entry no. 1" in pdf_text(response.content)
    listed = client.get(f"/api/horses/{kalle.id}/journal", headers=owner).json()
    assert sorted(row["number"] for row in listed) == [1, 2]
    assert client.get(f"/api/horses/{kalle.id}/journal", params={"q": "2"}, headers=owner).json()[0]["id"] == kalle_2["id"]  # searching a number finds the horse's own


def test_a_deleted_draft_gives_its_number_to_the_next_entry_but_a_finalized_one_never(client: TestClient, db_session: Session):
    org, kalle, people = _world(db_session)
    owner = people["owner"]
    first = _entry(client, kalle, owner, final=True, body="a")
    draft = _entry(client, kalle, owner, final=False, body="b")
    assert (first["number"], draft["number"]) == (1, 2)
    assert client.delete(_url(kalle, draft), headers={**owner, "If-Match": f'"{draft["version"]}"'}).status_code == 204
    assert _entry(client, kalle, owner, final=False, body="c")["number"] == 2  # nobody has seen no. 2: a draft is never sent or printed
    assert _entry(client, kalle, owner, final=False, body="d")["number"] == 3
