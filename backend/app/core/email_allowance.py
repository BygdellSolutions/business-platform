"""The organization's daily email allowance, shared by every module that sends mail with an attachment (invoices, receipts, journal entries).

A module registers the log table of what it sends (`register`); `count_since` adds them all up, failed attempts included, so the cap
holds across modules without one module importing another. `lock` serializes senders of one organization so parallel sends cannot all
pass the cap together.
"""

import uuid
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

_LOGS: list[type] = []


def register(model: type) -> None:
    """Count this log table (it has `organization_id` and `created_at`) toward the allowance."""
    if model not in _LOGS:
        _LOGS.append(model)


def lock(db: Session, organization_id: uuid.UUID) -> None:
    """Take the organization's email-allowance lock until the surrounding transaction ends. Call it BEFORE `count_since`: the sender
    then counts only after the previous sender's row is committed. (An advisory lock, not a row lock: there is no row to lock before the
    first email.)"""
    db.execute(text("select pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"email-allowance:{organization_id}"})


def count_since(db: Session, organization_id: uuid.UUID, since: datetime) -> int:
    """Every email attempt of the organization since `since` in every registered log, failed ones included."""
    return sum(db.scalar(select(func.count()).select_from(model).where(model.organization_id == organization_id, model.created_at >= since)) or 0 for model in _LOGS)
