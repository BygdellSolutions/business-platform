"""The horse-number migration: existing entries are numbered 1, 2, 3 per horse in the order they were created (a finalized one too, although it is frozen)."""

import uuid

from tests.test_migration_currency import _alembic, _downgrade, _execute, _scalar, _upgrade, scratch_url  # noqa: F401

BEFORE = "d6f8a0b2c4e1"
AFTER = "e7a9c1d3f5b4"


def _entry(url: str, org: uuid.UUID, horse: uuid.UUID, user: uuid.UUID, final: bool) -> uuid.UUID:
    row = uuid.uuid4()
    _execute(
        url,
        "insert into horse_journal_entries (id, organization_id, horse_id, visit_at, practitioner_name, marks, status, finalized_at, finalized_by, diagram_version) "
        "values (:r, :o, :h, now(), 'Someone', '[]'::jsonb, :s, :f, :u, 2)",
        r=row, o=org, h=horse, s="final" if final else "draft", f="2026-10-01T10:00:00+00:00" if final else None, u=user if final else None,
    )
    return row


def test_existing_entries_are_numbered_per_horse_in_creation_order(scratch_url: str):
    _upgrade(scratch_url, BEFORE)
    org, user, customer, kalle, pelle = (uuid.uuid4() for _ in range(5))
    _execute(scratch_url, "insert into organizations (id, name, default_currency) values (:o, 'Org', 'SEK')", o=org)
    _execute(scratch_url, "insert into users (id, email, name) values (:u, :e, 'User')", u=user, e=f"{user}@tests.invalid")
    _execute(scratch_url, "insert into customers (id, organization_id, customer_type, name) values (:c, :o, 'person', 'Anna')", c=customer, o=org)
    for horse, name in ((kalle, "Kalle"), (pelle, "Pelle")):
        _execute(scratch_url, "insert into horses (id, organization_id, name, owner_customer_id) values (:h, :o, :n, :c)", h=horse, o=org, c=customer, n=name)
    first_kalle = _entry(scratch_url, org, kalle, user, final=True)
    first_pelle = _entry(scratch_url, org, pelle, user, final=False)
    second_kalle = _entry(scratch_url, org, kalle, user, final=False)

    _upgrade(scratch_url, AFTER)

    def horse_number(row: uuid.UUID) -> int:
        return _scalar(scratch_url, "select horse_number from horse_journal_entries where id = :r", r=row)

    assert (horse_number(first_kalle), horse_number(second_kalle), horse_number(first_pelle)) == (1, 2, 1)  # Pelle's first is no. 1 although it is the org's second
    assert _scalar(scratch_url, "select status from horse_journal_entries where id = :r", r=first_kalle) == "final"  # still frozen

    _downgrade(scratch_url, BEFORE)
    assert _scalar(scratch_url, "select count(*) from horse_journal_entries where organization_id = :o", o=org) == 3
