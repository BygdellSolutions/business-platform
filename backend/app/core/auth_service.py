"""Authentication operations: login, password change, setup-link redemption and the operator functions.

Authentication answers "who is this user?" and nothing else. What a user may do in an organization is decided
by `organization_users` (see `app.core.tenant`); nothing here reads or writes a membership.

Login algorithm (everything that can fail looks the same from outside: `LoginFailed`):

    1. normalize the email; compute its HMAC (`identifier_hash`)
    2. throttle (`app.core.throttle.check_login`): cheap bounded counts, NO hashing yet  -> Throttled (429)
    3. take ONE bounded admission slot for password hashing                               -> AuthBusy (503)
    4. inside the slot: load user + credential; verify the password with exactly ONE Argon2 verification
       (a dummy hash when there is no user or no credential); if it was right and the stored hash is outdated,
       compute the new hash
    5. not valid (unknown, no credential, inactive, wrong password): record a `login_failure` event (unless the
       global valve is open), commit, LoginFailed
    6. valid: lock the user row, re-check it is still active, store a rehash, revoke the session the request
       presented (fixation defense), create a fresh session, enforce the session cap, record `login_success`,
       purge a small batch of old records, commit
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core import clock, email, jobs, mfa_service, passwords, rate_limit, security_events, sessions, throttle
from app.core.config import settings
from app.core.passwords import AuthBusy, admission
from app.core.tokens import hash_token, looks_like_token, new_token
from app.models import User
from app.models.auth import UserCredential, UserSetupToken

MAX_LOGIN_PASSWORD_LENGTH = 1024


class LoginFailed(Exception):
    """Wrong credentials, in every way they can be wrong. Carries no detail on purpose."""


class InvalidSetupLink(Exception):
    """A setup link that is unknown, used, revoked, expired or for a user who cannot use it."""


class PasswordProblem(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NameRequired(Exception):
    """A setup link for an account without a name was redeemed without one."""


class WrongCurrentPassword(Exception):
    pass


Throttled = throttle.Throttled

__all__ = ["AuthBusy", "InvalidSetupLink", "LoginFailed", "MfaRequired", "NameRequired", "PasswordProblem", "SessionIssued", "Throttled", "WrongCurrentPassword"]


@dataclass(frozen=True)
class SessionIssued:
    token: str
    csrf_token: str
    expires_at: datetime  # the absolute end; the idle limit can end it sooner
    user: User


@dataclass(frozen=True)
class MfaRequired:
    """The password was right, but this person has a second factor: no session yet, only a short-lived challenge to spend with a code."""

    challenge: str
    expires_at: datetime


def lock_user(db: Session, user_id) -> User | None:
    return db.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))


def _issue(db: Session, user: User, now: datetime, *, user_agent: str | None, source: str | None) -> SessionIssued:
    session, token, csrf = sessions.create_session(db, user, now, user_agent=user_agent, source=source)
    return SessionIssued(token=token, csrf_token=csrf, expires_at=session.absolute_expires_at, user=user)


def _housekeeping(db: Session, now: datetime) -> None:
    """A small bounded batch of expired records is removed whenever someone logs in."""
    security_events.purge_events(db, now, batch=200, max_batches=1)
    sessions.purge_records(db, now, batch=200, max_batches=1)
    mfa_service.purge_challenges(db, now)


def _start_session(db: Session, user: User, now: datetime, *, source: str, user_agent: str | None, presented_token: str | None, ident_hash: str) -> SessionIssued:
    """The one place a successful sign-in becomes a session (password alone, or password plus second factor)."""
    if presented_token is not None and looks_like_token(presented_token):
        db.execute(
            update(sessions.AuthSession)
            .where(sessions.AuthSession.token_hash == hash_token(presented_token), sessions.AuthSession.revoked_at.is_(None))
            .values(revoked_at=now, revoked_reason="rotated")
        )
    issued = _issue(db, user, now, user_agent=user_agent, source=source)
    security_events.record(db, "login_success", now, actor_user_id=user.id, source=source, ident_hash=ident_hash)
    _housekeeping(db, now)
    db.commit()
    return issued


def complete_login(db: Session, *, challenge: str, code: str, source: str, user_agent: str | None, presented_token: str | None) -> SessionIssued:
    """Second step of a sign-in: spend the challenge with a code from the app (or a recovery code). Wrong in any way is one
    generic failure; too many wrong codes is throttling."""
    now = clock.utcnow()
    try:
        user = mfa_service.complete_challenge(db, challenge, code, now, source)
    except (mfa_service.ChallengeInvalid, mfa_service.NotEnabled, mfa_service.InvalidCode):
        raise LoginFailed()
    locked = lock_user(db, user.id)
    if locked is None or not locked.is_active:
        raise LoginFailed()
    ident_hash = security_events.identifier_hash(security_events.normalize_email(locked.email))
    return _start_session(db, locked, now, source=source, user_agent=user_agent, presented_token=presented_token, ident_hash=ident_hash)


def login(db: Session, *, email: str, password: str, source: str, user_agent: str | None, presented_token: str | None) -> SessionIssued | MfaRequired:
    now = clock.utcnow()
    identifier = security_events.normalize_email(email)
    ident_hash = security_events.identifier_hash(identifier)
    decision = throttle.check_login(db, now, source, ident_hash)  # 2

    user: User | None = None
    valid = False
    new_hash: str | None = None
    if len(password) <= MAX_LOGIN_PASSWORD_LENGTH:
        with admission.slot():  # 3
            row = db.execute(select(User, UserCredential).outerjoin(UserCredential, UserCredential.user_id == User.id).where(User.email == identifier)).first()
            stored = None
            if row is not None and row[1] is not None:
                user, stored = row[0], row[1].password_hash
            elif row is not None:
                user = row[0]
            correct = passwords.verify(stored, password)  # 4: exactly one Argon2 verification
            valid = correct and stored is not None and user is not None and user.is_active
            if valid and passwords.needs_rehash(stored):
                new_hash = passwords.hash_password(password)

    if valid:
        locked = lock_user(db, user.id)  # 6
        # Re-read the credential under the lock: a password change or reset that committed while this request was verifying
        # leaves a different hash, and the old password must not start a session that the change just ended.
        current = db.scalar(select(UserCredential.password_hash).where(UserCredential.user_id == locked.id).execution_options(populate_existing=True)) if locked is not None else None
        if locked is None or not locked.is_active or current != stored:
            valid = False
        else:
            if new_hash is not None:
                db.execute(update(UserCredential).where(UserCredential.user_id == locked.id, UserCredential.password_hash == stored).values(password_hash=new_hash))
            if mfa_service.is_enabled(db, locked.id):
                token, expires_at = mfa_service.create_challenge(db, locked, now, source)
                db.commit()
                return MfaRequired(challenge=token, expires_at=expires_at)
            return _start_session(db, locked, now, source=source, user_agent=user_agent, presented_token=presented_token, ident_hash=ident_hash)

    if decision.record_failures:  # 5
        security_events.record(db, "login_failure", now, source=source, ident_hash=ident_hash)
    db.commit()
    raise LoginFailed()


def change_password(db: Session, *, user: User, session, current_password: str, new_password: str, source: str) -> None:
    now = clock.utcnow()
    throttle.check_actor_failures(db, now, "password_change_failure", settings.password_change_max_failures, user.id)
    problem = passwords.policy_problem(new_password, user.email)
    if problem is not None:
        raise PasswordProblem(problem)
    if len(current_password) > MAX_LOGIN_PASSWORD_LENGTH:
        raise WrongCurrentPassword()

    with admission.slot():
        credential = db.get(UserCredential, user.id)
        stored = credential.password_hash if credential is not None else None
        correct = passwords.verify(stored, current_password) and stored is not None
        new_hash = passwords.hash_password(new_password) if correct else None
    if not correct:
        security_events.record(db, "password_change_failure", now, actor_user_id=user.id, source=source)
        db.commit()
        raise WrongCurrentPassword()
    if new_password == current_password:
        raise PasswordProblem("The new password must differ from the current one.")

    locked = lock_user(db, user.id)
    if locked is None or not locked.is_active:
        raise WrongCurrentPassword()
    db.execute(update(UserCredential).where(UserCredential.user_id == user.id).values(password_hash=new_hash, password_changed_at=now))
    sessions.revoke_all_for_user(db, user.id, "password_changed", now, except_session_id=session.id)
    _revoke_links(db, user.id, now)
    jobs.enqueue(db, "auth.send_password_changed", queue="email", args={"user_id": str(user.id)})
    security_events.record(db, "password_changed", now, actor_user_id=user.id, source=source)
    db.commit()


def _revoke_links(db: Session, user_id, now: datetime, purpose: str | None = None) -> None:
    """Revoke the user's outstanding set-password links: all of them, or only those of one purpose."""
    of_purpose = () if purpose is None else (UserSetupToken.purpose == purpose,)
    db.execute(
        update(UserSetupToken)
        .where(UserSetupToken.user_id == user_id, UserSetupToken.used_at.is_(None), UserSetupToken.revoked_at.is_(None), *of_purpose)
        .values(revoked_at=now)
    )


def setup_link(token: str, *, ask_name: bool = False) -> str:
    # The token goes in the URL FRAGMENT: browsers never send it, so it reaches no server, log or referrer.
    # `?new` only tells the page to ask for the person's name too (it says nothing secret; the backend checks).
    return f"{settings.public_origin.rstrip('/')}/setup{'?new' if ask_name else ''}#{token}"


def issue_setup_token(db: Session, user: User, now: datetime, *, detail: str = "cli", purpose: str = "set_password") -> str:
    """A new single-use set-password link token for `user`. Returns the raw token ONCE.

    An operator's link ("set_password") revokes every outstanding one. A self-service one ("reset_password") revokes only
    earlier self-service links, so a stranger asking for a reset cannot cancel the link an operator just handed out.
    """
    _revoke_links(db, user.id, now, None if purpose == "set_password" else purpose)
    lifetime = timedelta(hours=settings.setup_token_ttl_hours) if purpose == "set_password" else timedelta(minutes=settings.password_reset_ttl_minutes)
    token = new_token()
    db.add(UserSetupToken(user_id=user.id, token_hash=hash_token(token), purpose=purpose, created_at=now, expires_at=now + lifetime))
    security_events.record(db, "setup_link_issued", now, actor_user_id=user.id, detail=detail)
    return token


# --- "Forgot password?" --------------------------------------------------------------------------------------------------------


class EmailNotSent(Exception):
    """Delivery failed in a way that may work later: the job raises so that it is retried."""


def request_password_reset(db: Session, *, address: str, source: str) -> None:
    """Queue the reset email. A known and an unknown address do the same work and leave no visible difference: one job
    carrying a user id (a random one when there is no account), which sends nothing for an id it does not know."""
    address = address.strip().lower()
    rate_limit.enforce("reset", f"s:{source}", settings.password_reset_per_source_per_hour, window=3600.0)
    allowed = rate_limit.allow("reset_email", address, settings.password_reset_per_email_per_hour, window=3600.0)
    account_id = db.scalar(select(User.id).where(User.email == address))
    if not allowed and account_id is not None and not _has_live_reset_link(db, account_id):
        # Anyone who types this address spends its budget, so the owner could be left with no usable link until the hour ends. While
        # none of the links already sent still works, one more is allowed (at most as many again as the budget, so twice in all: the inbox stays bounded).
        allowed = rate_limit.allow("reset_email_retry", address, settings.password_reset_per_email_per_hour, window=3600.0)
    if allowed:
        jobs.enqueue(db, "auth.send_password_reset", queue="email", args={"user_id": str(account_id or uuid.uuid4())})
        db.commit()


def _has_live_reset_link(db: Session, user_id: uuid.UUID) -> bool:
    return db.scalar(
        select(UserSetupToken.id).where(UserSetupToken.user_id == user_id, UserSetupToken.purpose == "reset_password", UserSetupToken.used_at.is_(None), UserSetupToken.expires_at > clock.utcnow()).limit(1)
    ) is not None


def _deliver(message: email.EmailMessage) -> None:
    result = email.send(message)
    if result.code in ("unavailable", "rate_limited", "unauthorized"):
        raise EmailNotSent(result.code)


def send_password_reset(db: Session, user_id) -> None:
    """The worker's half: make the link (it exists nowhere but in the email) and send it."""
    now = clock.utcnow()
    user = lock_user(db, user_id)
    if user is None or not user.is_active:
        return
    token = issue_setup_token(db, user, now, detail="reset", purpose="reset_password")
    link = setup_link(token, ask_name=not user.name)
    address = user.email
    db.commit()
    _deliver(email.EmailMessage(
        to=[address],
        subject="Reset your password",
        text=(
            "Someone asked to reset the password of your account.\n\n"
            f"Choose a new password here:\n{link}\n\n"
            f"The link works once, for {settings.password_reset_ttl_minutes} minutes.\n"
            "If you did not ask for this, you can ignore this email: your password has not changed."
        ),
    ))


def send_password_changed(db: Session, user_id) -> None:
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return
    _deliver(email.EmailMessage(
        to=[user.email],
        subject="Your password was changed",
        text=(
            "The password of your account was just changed.\n\n"
            "If this was not you, use \"Forgot password?\" on the sign-in page at once and contact support."
        ),
    ))


def _setup_failure(db: Session, now: datetime, source: str) -> InvalidSetupLink:
    security_events.record(db, "setup_failure", now, source=source)
    db.commit()
    return InvalidSetupLink()


def redeem_setup(db: Session, *, token: str, password: str, name: str | None = None, source: str, user_agent: str | None) -> SessionIssued | None:
    """Use a set-password link: sets the password, ends the user's other sessions, signs the user in.

    The link is consumed by one conditional UPDATE, so two simultaneous redemptions cannot both succeed.
    Password hashing happens only for a link that is still valid when first looked at, so garbage links cost
    no Argon2 work. A person with a second factor gets no session (None): a link proves a mailbox, not the factor,
    so they sign in with the new password and their code.
    """
    now = clock.utcnow()
    problem = passwords.policy_problem(password)
    if problem is not None:
        raise PasswordProblem(problem)
    token_hash = hash_token(token) if looks_like_token(token) else None

    def live():
        return (
            UserSetupToken.token_hash == token_hash,
            UserSetupToken.used_at.is_(None),
            UserSetupToken.revoked_at.is_(None),
            UserSetupToken.expires_at > now,
        )

    # Only a request WITHOUT a live link is held to the per-source budget: a live link is a secret nobody can guess, and checked first
    # the budget (one shared source while client addresses are not trusted) would let anyone lock every user out of their own link.
    if token_hash is None or db.scalar(select(UserSetupToken.id).where(*live())) is None:
        throttle.check_source_failures(db, now, "setup_failure", settings.setup_source_max_failures, source)
        raise _setup_failure(db, now, source)

    with admission.slot():
        new_hash = passwords.hash_password(password)

    try:
        with db.begin_nested():  # a savepoint: a request that cannot use the link must not consume it
            used = db.execute(update(UserSetupToken).where(*live()).values(used_at=now).returning(UserSetupToken.user_id, UserSetupToken.purpose)).first()
            if used is None:  # lost a race for the link
                raise InvalidSetupLink()
            user_id, purpose = used
            user = lock_user(db, user_id)
            if user is None or not user.is_active or passwords.policy_problem(password, user.email) is not None:
                raise InvalidSetupLink()
            if name:
                user.name = name
            elif not user.name:
                raise NameRequired()  # rolls the savepoint back: the link stays usable
            credential = db.get(UserCredential, user.id)
            if credential is None:
                db.add(UserCredential(user_id=user.id, password_hash=new_hash, password_changed_at=now))
            else:
                credential.password_hash = new_hash
                credential.password_changed_at = now
            sessions.revoke_all_for_user(db, user.id, "setup", now)
            _revoke_links(db, user.id, now)
            if credential is not None:
                jobs.enqueue(db, "auth.send_password_changed", queue="email", args={"user_id": str(user.id)})
            issued = None if mfa_service.is_enabled(db, user.id) else _issue(db, user, now, user_agent=user_agent, source=source)
            security_events.record(db, "setup_redeemed", now, actor_user_id=user.id, source=source, detail=purpose)
    except InvalidSetupLink:
        raise _setup_failure(db, now, source) from None
    db.commit()
    return issued


def set_user_active(db: Session, user: User, active: bool, now: datetime) -> int:
    """Enable or disable a user (operator action). Disabling also revokes every session. Returns revoked sessions."""
    locked = lock_user(db, user.id)
    locked.is_active = active
    revoked = 0
    if not active:
        revoked = sessions.revoke_all_for_user(db, locked.id, "disabled", now)
    security_events.record(db, "user_enabled" if active else "user_disabled", now, actor_user_id=locked.id, detail="cli")
    return revoked


def set_owned_limit(db: Session, user: User, limit: int, now: datetime) -> bool:
    """Set how many organizations the account may own (operator action; an entitlement, not a role).

    The same user-row lock that every path to ownership takes, so a lowered limit either waits for a grant in flight
    or happens first and refuses it. Lowering it below what the account owns now removes nothing: it only stops the
    account from gaining more. Returns whether the value changed.
    """
    if limit < 0:
        raise ValueError("the limit cannot be negative")
    locked = lock_user(db, user.id)
    changed = locked.max_owned_organizations != limit
    locked.max_owned_organizations = limit
    security_events.record(db, "capability_changed", now, actor_user_id=locked.id, detail=f"owned_limit:{limit}:cli" + ("" if changed else ":unchanged"))
    return changed
