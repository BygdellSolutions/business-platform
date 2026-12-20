"""Self-service password recovery: the public request, the queued email with its single-use link, and what using it does."""

from datetime import timedelta

import pytest
from sqlalchemy import text

from app.core import auth_service, clock, email, passwords, rate_limit
from app.core.config import settings
from app.models import UserCredential
from app.scripts import admin
from tests.auth_support import PASSWORD, active_sessions, events, login, login_user, make_session

pytestmark = pytest.mark.usefixtures("session_mode")

REQUEST = "/api/auth/password-reset"
SETUP = "/api/auth/setup"
NEW_PASSWORD = "a freshly chosen long passphrase"


@pytest.fixture(autouse=True)
def fresh_budgets():
    rate_limit.reset()
    yield
    rate_limit.reset()


@pytest.fixture
def outbox(monkeypatch):
    """What would have been sent; `outbox.result` decides how the provider answers."""

    class Outbox(list):
        result = email.SendResult(True, "sent")

    box = Outbox()

    def send(message):
        box.append(message)
        return box.result

    monkeypatch.setattr(email, "send", send)
    return box


def ask(session_client, address):
    return session_client.post(REQUEST, json={"email": address})


def queued(db, task):
    return [row.args for row in db.execute(text("select args from procrastinate_jobs where task_name = :t order by id"), {"t": task})]


def link_in(message):
    return next(word for word in message.text.split() if "/setup#" in word).split("#", 1)[1]


def send_reset(db, user):
    auth_service.send_password_reset(db, user.id)


def test_a_request_queues_a_job_with_an_id_only_and_sends_nothing_itself(session_client, db_session, outbox):
    user = login_user(db_session, email="ada@example.test")

    response = ask(session_client, " Ada@Example.TEST ")

    assert response.status_code == 202
    assert queued(db_session, "auth.send_password_reset") == [{"user_id": str(user.id)}]
    assert outbox == []
    assert db_session.execute(text("select count(*) from user_setup_tokens")).scalar_one() == 0


def test_an_unknown_address_is_answered_and_queued_exactly_the_same(session_client, db_session, outbox):
    login_user(db_session, email="ada@example.test")

    known, unknown = ask(session_client, "ada@example.test"), ask(session_client, "nobody@example.test")

    assert (known.status_code, known.content) == (unknown.status_code, unknown.content)
    jobs = queued(db_session, "auth.send_password_reset")
    assert len(jobs) == 2 and set(jobs[1]) == {"user_id"}
    auth_service.send_password_reset(db_session, jobs[1]["user_id"])
    assert outbox == []


def test_the_email_carries_a_short_lived_single_use_link(db_session, outbox):
    user = login_user(db_session, email="ada@example.test", name="Ada")

    send_reset(db_session, user)

    (message,) = outbox
    assert message.to == ["ada@example.test"]
    assert settings.public_origin.rstrip("/") + "/setup#" in message.text
    row = db_session.execute(text("select purpose, created_at, expires_at from user_setup_tokens")).one()
    assert row.purpose == "reset_password"
    assert row.expires_at - row.created_at == timedelta(minutes=settings.password_reset_ttl_minutes)
    assert link_in(message) not in " ".join(str(v) for r in db_session.execute(text("select * from security_events")) for v in r)


def test_a_disabled_user_gets_no_email(db_session, outbox):
    user = login_user(db_session)
    admin.disable_user(db_session, email=user.email)

    send_reset(db_session, user)

    assert outbox == []


@pytest.mark.parametrize("code", ["unavailable", "rate_limited", "unauthorized"])
def test_a_delivery_that_may_work_later_raises_so_the_job_is_retried(db_session, outbox, code):
    user = login_user(db_session)
    outbox.result = email.SendResult(False, code)

    with pytest.raises(auth_service.EmailNotSent):
        send_reset(db_session, user)


def test_a_new_link_replaces_the_previous_reset_link_but_not_an_operators_link(session_client, db_session, outbox):
    user = login_user(db_session, name="Ada")
    operator = admin.reissue_setup_link(db_session, email=user.email).split("#", 1)[1]

    send_reset(db_session, user)
    send_reset(db_session, user)
    first, second = link_in(outbox[0]), link_in(outbox[1])

    assert session_client.post(SETUP, json={"token": first, "password": NEW_PASSWORD}).status_code == 400
    assert session_client.post(SETUP, json={"token": second, "password": NEW_PASSWORD}).status_code == 200
    assert session_client.post(SETUP, json={"token": operator, "password": NEW_PASSWORD}).status_code == 400  # used up with the reset


def test_using_the_link_changes_the_password_ends_other_sessions_and_queues_a_notice(session_client, db_session, outbox):
    user = login_user(db_session, name="Ada")
    old = make_session(db_session, user)
    send_reset(db_session, user)

    response = session_client.post(SETUP, json={"token": link_in(outbox[0]), "password": NEW_PASSWORD})

    assert response.status_code == 200 and response.json()["token"]
    assert old.session.id not in [s.id for s in active_sessions(db_session, user)]
    assert login(session_client, user.email, NEW_PASSWORD).status_code == 200
    assert login(session_client, user.email, PASSWORD).status_code == 401
    assert queued(db_session, "auth.send_password_changed") == [{"user_id": str(user.id)}]
    assert ("setup_redeemed", "reset_password") in [(e.event_type, e.detail) for e in events(db_session)]


def test_a_person_with_a_second_factor_gets_no_session_from_a_link(session_client, db_session, outbox):
    user = login_user(db_session, name="Ada")
    db_session.execute(text("insert into user_mfa (user_id, seed, enabled_at) values (:u, :s, now())"), {"u": user.id, "s": "0" * 32})
    send_reset(db_session, user)

    response = session_client.post(SETUP, json={"token": link_in(outbox[0]), "password": NEW_PASSWORD})

    assert response.status_code == 200 and response.json() == {"sign_in_required": True}
    assert active_sessions(db_session, user) == []
    credential = db_session.get(UserCredential, user.id, populate_existing=True)
    assert passwords.verify(credential.password_hash, NEW_PASSWORD)


def test_changing_the_password_kills_a_pending_reset_link_and_queues_a_notice(session_client, db_session, outbox):
    user = login_user(db_session, name="Ada")
    send_reset(db_session, user)
    handle = make_session(db_session, user)

    changed = session_client.post("/api/auth/change-password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}, headers=handle.headers)

    assert changed.status_code == 204
    assert session_client.post(SETUP, json={"token": link_in(outbox[0]), "password": "yet another long passphrase"}).status_code == 400
    assert queued(db_session, "auth.send_password_changed") == [{"user_id": str(user.id)}]


def test_the_notice_names_no_secret(db_session, outbox):
    user = login_user(db_session, email="ada@example.test")

    auth_service.send_password_changed(db_session, user.id)

    (message,) = outbox
    assert message.to == ["ada@example.test"] and "/setup#" not in message.text


def test_requests_for_one_address_stop_queuing_without_saying_so(session_client, db_session):
    ada = login_user(db_session, email="ada@example.test")
    auth_service.issue_setup_token(db_session, ada, clock.utcnow(), purpose="reset_password")  # a link that still works: the budget holds
    db_session.commit()

    answers = [ask(session_client, "ada@example.test").status_code for _ in range(settings.password_reset_per_email_per_hour + 2)]

    assert set(answers) == {202}
    assert len(queued(db_session, "auth.send_password_reset")) == settings.password_reset_per_email_per_hour


def test_a_person_with_no_working_link_can_still_get_one_when_strangers_spent_the_budget(session_client, db_session):
    ada = login_user(db_session, email="ada@example.test")
    budget = settings.password_reset_per_email_per_hour
    for _ in range(budget):  # strangers typing her address use up the hourly budget
        assert ask(session_client, "ada@example.test").status_code == 202
    assert len(queued(db_session, "auth.send_password_reset")) == budget

    # none of the links sent has worked or is live yet (they expired): her own request is not dropped
    assert ask(session_client, "ada@example.test").status_code == 202
    assert len(queued(db_session, "auth.send_password_reset")) == budget + 1
    # but it is bounded: twice the budget in all
    for _ in range(budget * 2):
        ask(session_client, "ada@example.test")
    assert len(queued(db_session, "auth.send_password_reset")) == budget * 2
    assert ada is not None


def test_one_source_asking_for_many_addresses_is_refused(session_client, db_session):
    answers = [ask(session_client, f"user{i}@example.test").status_code for i in range(settings.password_reset_per_source_per_hour + 1)]

    assert answers[-1] == 429 and set(answers[:-1]) == {202}


def test_the_endpoint_does_not_exist_outside_session_mode(session_client, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "dev")
    assert ask(session_client, "ada@example.test").status_code == 404


def test_a_real_worker_process_runs_the_queued_reset(monkeypatch):
    """Real commits and a second process: the task is registered, imports on its own and writes the link."""
    from app.core.db import SessionLocal
    from app.core.jobs import enqueue
    from tests.auth_support import build_committed_user, purge_committed
    from tests.test_job_queue import worker

    user = build_committed_user()
    try:
        with SessionLocal() as db:
            job = enqueue(db, "auth.send_password_reset", queue="email", args={"user_id": str(user.id)})
            db.commit()
        done = worker(("EMAIL_PROVIDER", "log"))
        with SessionLocal() as db:
            status = db.execute(text("select status::text from procrastinate_jobs where id = :j"), {"j": job}).scalar_one()
            links = db.execute(text("select count(*) from user_setup_tokens where user_id = :u and purpose = 'reset_password'"), {"u": user.id}).scalar_one()
        assert (status, links) == ("succeeded", 1), done.stderr[-2000:]
    finally:
        with SessionLocal() as db:
            db.execute(text("delete from procrastinate_jobs where args->>'user_id' = :u"), {"u": str(user.id)})
            db.commit()
        purge_committed([user])


def test_a_reset_request_cannot_cancel_an_operators_link(session_client, db_session, outbox):
    user = login_user(db_session, name="Ada")
    operator = admin.reissue_setup_link(db_session, email=user.email).split("#", 1)[1]

    send_reset(db_session, user)

    assert session_client.post(SETUP, json={"token": operator, "password": NEW_PASSWORD}).status_code == 200
