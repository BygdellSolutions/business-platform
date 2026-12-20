"""Scheduling: appointments. Tenant isolation first, then who may do what, validation, concurrency and what protects a booked record."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Role
from tests.factories import add_member, make_customer, make_horse, make_org, make_user

HORSE = lambda horse: {"subject_type": "horse", "subject_id": str(horse.id)}  # noqa: E731
MORNING = {"starts_at": "2030-10-21T09:00:00+02:00", "ends_at": "2030-10-21T10:00:00+02:00"}
WINDOW = {"from": "2030-10-21T00:00:00+02:00", "to": "2030-10-28T00:00:00+02:00"}


IDS: dict[str, str] = {}  # the user id behind each set of headers, by email


def _person(db: Session, org, role: Role, name: str):
    user = make_user(db, name=name)
    add_member(db, org, user, role)
    IDS[user.email] = str(user.id)
    return user, {"X-Dev-User-Email": user.email}


def _prac(headers) -> dict:
    """The practitioner a booking needs: the person whose headers these are (every booking is for a real person)."""
    return {"practitioner_user_id": IDS[headers["X-Dev-User-Email"]]}


@pytest.fixture
def world(db_session: Session):
    org = make_org(db_session)
    anna = make_customer(db_session, org, "Anna Andersson")
    kalle = make_horse(db_session, org, "Kalle", owner=anna)
    people = {name: _person(db_session, org, role, name.title()) for name, role in (("owner", Role.OWNER), ("employee", Role.EMPLOYEE), ("accountant", Role.ACCOUNTANT), ("viewer", Role.VIEWER))}
    return org, anna, kalle, people


def _book(client: TestClient, headers, **body) -> dict:
    response = client.post("/api/appointments", json={"title": "Massage", **MORNING, **_prac(headers), **body}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _listed(client: TestClient, headers, **params) -> list[dict]:
    response = client.get("/api/appointments", params={**WINDOW, **params}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _etag(appointment: dict) -> dict:
    return {"If-Match": f'"{appointment["version"]}"'}


def test_a_done_appointment_is_neither_cancelled_nor_deleted(client: TestClient, world):
    _, _, _, people = world
    _, headers = people["employee"]
    old = _book(client, headers, starts_at="2020-10-19T09:00:00+02:00", ends_at="2020-10-19T10:00:00+02:00")

    cancel = client.patch(f"/api/appointments/{old['id']}", json={"status": "cancelled"}, headers={**headers, **_etag(old)})
    assert cancel.status_code == 409 and cancel.json()["detail"]["code"] == "appointment_done"
    delete = client.delete(f"/api/appointments/{old['id']}", headers={**headers, **_etag(old)})
    assert delete.status_code == 409 and delete.json()["detail"]["code"] == "appointment_done"
    # its details can still be corrected, and nothing above changed it
    fixed = client.patch(f"/api/appointments/{old['id']}", json={"location": "Stable 3"}, headers={**headers, **_etag(old)})
    assert fixed.status_code == 200 and fixed.json()["status"] == "scheduled"


def test_an_upcoming_appointment_and_a_cancelled_old_one_can_still_be_removed(client: TestClient, world):
    _, _, _, people = world
    _, headers = people["employee"]
    coming = _book(client, headers)
    assert client.patch(f"/api/appointments/{coming['id']}", json={"status": "cancelled"}, headers={**headers, **_etag(coming)}).status_code == 200
    soon = _book(client, headers)
    assert client.delete(f"/api/appointments/{soon['id']}", headers={**headers, **_etag(soon)}).status_code == 204
    # a cancelled appointment is not "done" even when its time has passed: it never happened, so it can still be removed
    never = _book(client, headers)
    cancelled = client.patch(f"/api/appointments/{never['id']}", json={"status": "cancelled"}, headers={**headers, **_etag(never)}).json()
    moved = client.patch(f"/api/appointments/{never['id']}", json={"starts_at": "2020-10-19T09:00:00+02:00", "ends_at": "2020-10-19T10:00:00+02:00"}, headers={**headers, **_etag(cancelled)}).json()
    assert client.delete(f"/api/appointments/{never['id']}", headers={**headers, **_etag(moved)}).status_code == 204


def test_book_read_change_and_remove(client: TestClient, world):
    _, anna, kalle, people = world
    employee, headers = people["employee"]
    booked = _book(client, headers, practitioner_user_id=str(employee.id), customer_id=str(anna.id), subjects=[HORSE(kalle)], location="Stable 3")
    assert (booked["number"], booked["status"], booked["version"]) == (1, "scheduled", 1)
    assert (booked["practitioner_name"], booked["customer_name"], [s["label"] for s in booked["subjects"]]) == ("Employee", "Anna Andersson", ["Kalle"])
    assert _book(client, headers)["number"] == 2

    assert client.get(f"/api/appointments/{booked['id']}", headers=headers).json()["location"] == "Stable 3"
    moved = client.patch(f"/api/appointments/{booked['id']}", json={"starts_at": "2030-10-21T11:00:00+02:00", "ends_at": "2030-10-21T12:00:00+02:00", "location": None}, headers={**headers, **_etag(booked)})
    assert moved.status_code == 200, moved.text
    assert (moved.json()["version"], moved.json()["location"]) == (2, None)

    assert client.delete(f"/api/appointments/{booked['id']}", headers={**headers, **_etag(moved.json())}).status_code == 204
    assert client.get(f"/api/appointments/{booked['id']}", headers=headers).status_code == 404


def test_the_list_shows_what_overlaps_the_window_and_hides_cancelled(client: TestClient, world):
    _, _, _, people = world
    _, headers = people["owner"]
    inside = _book(client, headers, title="Inside")
    _book(client, headers, title="Before", starts_at="2030-10-20T09:00:00+02:00", ends_at="2030-10-20T10:00:00+02:00")
    _book(client, headers, title="After", starts_at="2030-10-28T00:00:00+02:00", ends_at="2030-10-28T01:00:00+02:00")  # starts exactly when the window ends
    _book(client, headers, title="Overlaps the start", starts_at="2030-10-20T23:00:00+02:00", ends_at="2030-10-21T01:00:00+02:00")
    cancelled = _book(client, headers, title="Cancelled")
    client.patch(f"/api/appointments/{cancelled['id']}", json={"status": "cancelled"}, headers={**headers, **_etag(cancelled)})

    assert [a["title"] for a in _listed(client, headers)] == ["Overlaps the start", "Inside"]
    assert {a["title"] for a in _listed(client, headers, include_cancelled=True)} == {"Overlaps the start", "Inside", "Cancelled"}
    assert inside["id"] in {a["id"] for a in _listed(client, headers)}


def test_the_list_can_be_narrowed_to_one_practitioner_or_customer(client: TestClient, world):
    _, anna, _, people = world
    employee, employee_headers = people["employee"]
    owner, owner_headers = people["owner"]
    _book(client, owner_headers, title="Owner's", practitioner_user_id=str(owner.id))
    _book(client, owner_headers, title="Employee's", practitioner_user_id=str(employee.id), customer_id=str(anna.id))
    _book(client, owner_headers, title="Nobody's")
    assert [a["title"] for a in _listed(client, owner_headers, practitioner_user_id=str(employee.id))] == ["Employee's"]
    assert [a["title"] for a in _listed(client, owner_headers, customer_id=str(anna.id))] == ["Employee's"]
    assert len(_listed(client, owner_headers)) == 3


# --- tenant isolation: Organization A and Organization B both have an "Anna" and a "Kalle" ---------------------------------------------


@pytest.fixture
def two_organizations(client: TestClient, db_session: Session, world):
    org, anna, kalle, people = world
    other = make_org(db_session, "Other")
    their_anna = make_customer(db_session, other, "Anna Andersson")
    their_kalle = make_horse(db_session, other, "Kalle", owner=their_anna)
    their_owner, their_headers = _person(db_session, other, Role.OWNER, "Their Owner")
    theirs = _book(client, their_headers, title="Theirs", practitioner_user_id=str(their_owner.id), customer_id=str(their_anna.id), subjects=[HORSE(their_kalle)])
    return people, theirs, their_anna, their_kalle, their_owner, their_headers


def test_another_organizations_appointments_are_invisible(client: TestClient, two_organizations):
    people, theirs, *_ = two_organizations
    _, headers = people["owner"]
    assert _listed(client, headers) == []
    assert client.get(f"/api/appointments/{theirs['id']}", headers=headers).status_code == 404
    assert client.patch(f"/api/appointments/{theirs['id']}", json={"title": "Mine now"}, headers={**headers, **_etag(theirs)}).status_code == 404
    assert client.delete(f"/api/appointments/{theirs['id']}", headers={**headers, **_etag(theirs)}).status_code == 404
    assert client.get(f"/api/appointments/{theirs['id']}", headers=two_organizations[5]).json()["title"] == "Theirs"  # untouched


def test_an_appointment_cannot_point_at_another_organizations_records(client: TestClient, two_organizations):
    people, _, their_anna, their_kalle, their_owner, _ = two_organizations
    _, headers = people["owner"]
    for body in (
        {"customer_id": str(their_anna.id)},
        {"practitioner_user_id": str(their_owner.id)},
        {"subjects": [HORSE(their_kalle)]},
    ):
        response = client.post("/api/appointments", json={"title": "x", **MORNING, **_prac(headers), **body}, headers=headers)
        assert response.status_code == 422, (body, response.text)
        assert _listed(client, headers) == []  # nothing was saved
    mine = _book(client, headers)
    for body in ({"customer_id": str(their_anna.id)}, {"practitioner_user_id": str(their_owner.id)}, {"subjects": [HORSE(their_kalle)]}):
        assert client.patch(f"/api/appointments/{mine['id']}", json=body, headers={**headers, **_etag(mine)}).status_code == 422


# --- who may do what -----------------------------------------------------------------------------------------------------------------


def test_everyone_may_look_but_a_viewer_may_not_book(client: TestClient, world):
    _, _, _, people = world
    booked = _book(client, people["owner"][1])
    for name in ("owner", "employee", "accountant", "viewer"):
        assert [a["id"] for a in _listed(client, people[name][1])] == [booked["id"]]
        assert client.get(f"/api/appointments/{booked['id']}", headers=people[name][1]).status_code == 200
    viewer = people["viewer"][1]
    assert client.post("/api/appointments", json={"title": "x", **MORNING, **_prac(people["owner"][1])}, headers=viewer).status_code == 403
    assert client.patch(f"/api/appointments/{booked['id']}", json={"title": "x"}, headers={**viewer, **_etag(booked)}).status_code == 403
    assert client.delete(f"/api/appointments/{booked['id']}", headers={**viewer, **_etag(booked)}).status_code == 403


@pytest.mark.parametrize("role", ["accountant", "viewer"])
def test_only_those_who_do_the_work_can_be_the_practitioner(client: TestClient, world, role):
    _, _, _, people = world
    response = client.post("/api/appointments", json={"title": "x", **MORNING, "practitioner_user_id": str(people[role][0].id)}, headers=people["owner"][1])
    assert response.status_code == 422


# --- validation -----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"starts_at": "2030-10-21T09:00:00", "ends_at": "2030-10-21T10:00:00"},  # no time zone: which moment would that be?
        {"starts_at": "2030-10-21T10:00:00+02:00", "ends_at": "2030-10-21T09:00:00+02:00"},
        {"starts_at": "2030-10-21T09:00:00+02:00", "ends_at": "2030-10-21T09:00:00+02:00"},
        {"starts_at": "2030-10-21T09:00:00+02:00", "ends_at": "2030-10-29T09:00:00+02:00"},  # longer than a week
        {"title": "   "},
        {"subjects": [{"subject_type": "horse"}]},  # a subject is a type and an id together
        {"subjects": [{"subject_type": "horse", "subject_id": "00000000-0000-4000-8000-000000000001"}] * 2},  # the same horse twice
        {"organization_id": "00000000-0000-0000-0000-000000000000"},
    ],
)
def test_bad_bookings_are_refused(client: TestClient, world, body):
    assert client.post("/api/appointments", json={"title": "x", **MORNING, **_prac(world[3]["owner"][1]), **body}, headers=world[3]["owner"][1]).status_code == 422


@pytest.mark.parametrize("params", [{"from": WINDOW["from"]}, {"from": "2030-10-21T00:00:00", "to": "2030-10-22T00:00:00"}, {"from": WINDOW["to"], "to": WINDOW["from"]}, {"from": "2030-01-01T00:00:00+00:00", "to": "2030-12-31T00:00:00+00:00"}])
def test_the_list_needs_a_sensible_window(client: TestClient, world, params):
    assert client.get("/api/appointments", params=params, headers=world[3]["owner"][1]).status_code == 422


def test_changing_the_end_before_the_start_is_refused_and_leaves_the_booking(client: TestClient, world):
    headers = world[3]["owner"][1]
    booked = _book(client, headers)
    response = client.patch(f"/api/appointments/{booked['id']}", json={"ends_at": "2030-10-21T08:00:00+02:00"}, headers={**headers, **_etag(booked)})
    assert response.status_code == 422
    assert client.get(f"/api/appointments/{booked['id']}", headers=headers).json()["ends_at"] == booked["ends_at"]


# --- concurrency ----------------------------------------------------------------------------------------------------------------------


def test_a_change_needs_the_version_the_caller_saw(client: TestClient, world):
    headers = world[3]["owner"][1]
    booked = _book(client, headers)
    assert client.patch(f"/api/appointments/{booked['id']}", json={"title": "x"}, headers=headers).status_code == 428
    assert client.patch(f"/api/appointments/{booked['id']}", json={"title": "x"}, headers={**headers, **_etag(booked)}).status_code == 200
    stale = client.patch(f"/api/appointments/{booked['id']}", json={"title": "y"}, headers={**headers, **_etag(booked)})  # the old version again
    assert (stale.status_code, stale.json()["detail"]["code"]) == (409, "stale_record")
    assert client.delete(f"/api/appointments/{booked['id']}", headers={**headers, **_etag(booked)}).status_code == 409
    assert client.get(f"/api/appointments/{booked['id']}", headers=headers).json()["title"] == "x"


def test_a_save_that_changes_nothing_moves_no_version(client: TestClient, world):
    headers = world[3]["owner"][1]
    booked = _book(client, headers)
    same = client.patch(f"/api/appointments/{booked['id']}", json={"title": booked["title"]}, headers={**headers, **_etag(booked)})
    assert same.json()["version"] == booked["version"]


# --- what a booking protects ----------------------------------------------------------------------------------------------------------


def test_a_customer_or_horse_with_a_booking_cannot_be_deleted(client: TestClient, db_session: Session, world):
    from app.core.entity_registry import registry

    _, anna, kalle, people = world
    headers = people["owner"][1]
    booked = _book(client, headers, customer_id=str(anna.id), subjects=[HORSE(kalle)])
    assert client.delete(f"/api/customers/{anna.id}", headers=headers).status_code == 409
    assert registry.is_referenced(db_session, kalle)  # horses are never deleted through the API; the guard is what any deletion path asks
    client.delete(f"/api/appointments/{booked['id']}", headers={**headers, **_etag(booked)})
    assert not registry.is_referenced(db_session, kalle)
    assert client.delete(f"/api/customers/{anna.id}", headers=headers).status_code in (204, 409)  # the horse's owner link still holds it


def test_the_history_records_booking_changes_and_removal(client: TestClient, db_session: Session, world):
    from sqlalchemy import select

    from app.models import AuditEvent

    headers = world[3]["owner"][1]
    booked = _book(client, headers)
    changed = client.patch(f"/api/appointments/{booked['id']}", json={"title": "Moved"}, headers={**headers, **_etag(booked)}).json()
    client.delete(f"/api/appointments/{booked['id']}", headers={**headers, **_etag(changed)})
    actions = [e.action for e in db_session.scalars(select(AuditEvent).where(AuditEvent.entity_type == "appointment").order_by(AuditEvent.id))]
    assert actions == ["created", "updated", "deleted"]


# --- several horses on one appointment (a stable books one long session) --------------------------------------------------------------


def test_one_appointment_can_be_about_several_horses_listed_by_name(client: TestClient, db_session: Session, world):
    _, anna, kalle, people = world
    headers = people["owner"][1]
    storm, bella = make_horse(db_session, world[0], "Storm", owner=anna), make_horse(db_session, world[0], "Bella", owner=anna)
    booked = _book(client, headers, title="Stable day", subjects=[HORSE(storm), HORSE(kalle), HORSE(bella)])
    assert [s["label"] for s in booked["subjects"]] == ["Bella", "Kalle", "Storm"]  # by name, whatever order they were sent in
    assert [s["label"] for s in _listed(client, headers)[0]["subjects"]] == ["Bella", "Kalle", "Storm"]

    fewer = client.patch(f"/api/appointments/{booked['id']}", json={"subjects": [HORSE(kalle)]}, headers={**headers, **_etag(booked)}).json()
    assert [s["label"] for s in fewer["subjects"]] == ["Kalle"] and fewer["version"] == booked["version"] + 1
    same = client.patch(f"/api/appointments/{booked['id']}", json={"subjects": [HORSE(kalle)]}, headers={**headers, **_etag(fewer)}).json()
    assert same["version"] == fewer["version"]  # the same horses again change nothing
    none = client.patch(f"/api/appointments/{booked['id']}", json={"subjects": []}, headers={**headers, **_etag(same)}).json()
    assert none["subjects"] == []
    other_fields = client.patch(f"/api/appointments/{booked['id']}", json={"title": "Renamed"}, headers={**headers, **_etag(none)}).json()
    assert other_fields["subjects"] == []  # a save without `subjects` leaves them alone


def test_a_save_without_subjects_leaves_the_horses(client: TestClient, world):
    _, _, kalle, people = world
    headers = people["owner"][1]
    booked = _book(client, headers, subjects=[HORSE(kalle)])
    renamed = client.patch(f"/api/appointments/{booked['id']}", json={"title": "Renamed"}, headers={**headers, **_etag(booked)}).json()
    assert [s["label"] for s in renamed["subjects"]] == ["Kalle"]


def test_every_horse_in_the_list_must_belong_to_this_organization(client: TestClient, db_session: Session, world, two_organizations):
    _, anna, kalle, people = world
    headers = people["owner"][1]
    their_kalle = two_organizations[3]
    assert client.post("/api/appointments", json={"title": "x", **MORNING, **_prac(headers), "subjects": [HORSE(kalle), HORSE(their_kalle)]}, headers=headers).status_code == 422
    assert _listed(client, headers) == []  # not even the horse that was fine was saved
    mine = _book(client, headers, subjects=[HORSE(kalle)])
    response = client.patch(f"/api/appointments/{mine['id']}", json={"subjects": [HORSE(kalle), HORSE(their_kalle)]}, headers={**headers, **_etag(mine)})
    assert response.status_code == 422
    assert [s["label"] for s in client.get(f"/api/appointments/{mine['id']}", headers=headers).json()["subjects"]] == ["Kalle"]


def test_an_appointment_takes_at_most_fifty_horses(client: TestClient, world):
    _, _, _, people = world
    many = [{"subject_type": "horse", "subject_id": str(uuid4())} for _ in range(51)]
    assert client.post("/api/appointments", json={"title": "x", **MORNING, **_prac(people["owner"][1]), "subjects": many}, headers=people["owner"][1]).status_code == 422


def test_the_history_names_the_horses_of_a_booking(client: TestClient, db_session: Session, world):
    from sqlalchemy import select

    from app.models import AuditEvent

    _, anna, kalle, people = world
    headers = people["owner"][1]
    storm = make_horse(db_session, world[0], "Storm", owner=anna)
    booked = _book(client, headers, subjects=[HORSE(kalle)])
    client.patch(f"/api/appointments/{booked['id']}", json={"subjects": [HORSE(kalle), HORSE(storm)]}, headers={**headers, **_etag(booked)})
    events = list(db_session.scalars(select(AuditEvent).where(AuditEvent.entity_type == "appointment").order_by(AuditEvent.id)))
    assert [e.changes["subjects"] for e in events] == [{"from": None, "to": "Kalle"}, {"from": "Kalle", "to": "Kalle, Storm"}]


# --- the practitioner is always a real person --------------------------------------------------------------------------------------------------


def test_a_booking_needs_a_practitioner_and_cannot_be_left_without_one(client: TestClient, world):
    headers = world[3]["owner"][1]
    without = client.post("/api/appointments", json={"title": "x", **MORNING}, headers=headers)
    assert without.status_code == 422 and "practitioner_user_id" in without.text
    assert client.post("/api/appointments", json={"title": "x", **MORNING, "practitioner_user_id": None}, headers=headers).status_code == 422
    booked = _book(client, headers)
    cleared = client.patch(f"/api/appointments/{booked['id']}", json={"practitioner_user_id": None}, headers={**headers, **_etag(booked)})
    assert cleared.status_code == 422  # a person can be changed to another person, not to nobody
    assert client.get(f"/api/appointments/{booked['id']}", headers=headers).json()["practitioner_user_id"] == booked["practitioner_user_id"]


def test_an_older_booking_without_a_practitioner_still_reads_and_can_be_given_one(client: TestClient, db_session: Session, world):
    from sqlalchemy import update

    from app.modules.scheduling.models import Appointment

    headers = world[3]["owner"][1]
    booked = _book(client, headers, title="Older")
    db_session.execute(update(Appointment).where(Appointment.id == booked["id"]).values(practitioner_user_id=None))  # as bookings were before
    db_session.flush()
    older = client.get(f"/api/appointments/{booked['id']}", headers=headers).json()
    assert older["practitioner_user_id"] is None and older["practitioner_name"] is None
    other = _prac(world[3]["employee"][1])
    fixed = client.patch(f"/api/appointments/{booked['id']}", json=other, headers={**headers, "If-Match": f'"{older["version"]}"'})
    assert fixed.status_code == 200 and fixed.json()["practitioner_user_id"] == other["practitioner_user_id"]


def test_a_done_appointment_cannot_be_reopened_by_moving_its_end(client: TestClient, world):
    _, _, _, people = world
    _, headers = people["employee"]
    old = _book(client, headers, starts_at="2020-10-19T09:00:00+02:00", ends_at="2020-10-19T10:00:00+02:00")

    # moving the end into the future would make the appointment "not done" and let it be cancelled or deleted afterwards
    reopen = client.patch(f"/api/appointments/{old['id']}", json={"ends_at": "2030-10-19T10:00:00+02:00"}, headers={**headers, **_etag(old)})
    assert reopen.status_code == 409 and reopen.json()["detail"]["code"] == "appointment_done"
    # correcting it within the past still works, and so does moving an upcoming appointment
    fixed = client.patch(f"/api/appointments/{old['id']}", json={"ends_at": "2020-10-19T10:30:00+02:00"}, headers={**headers, **_etag(old)})
    assert fixed.status_code == 200
    coming = _book(client, headers)
    moved = client.patch(f"/api/appointments/{coming['id']}", json={"ends_at": "2030-10-21T11:00:00+02:00"}, headers={**headers, **_etag(coming)})
    assert moved.status_code == 200
