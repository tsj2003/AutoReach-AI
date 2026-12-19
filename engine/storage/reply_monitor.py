"""Explicit sender consent, worker liveness and separate read-only test evidence."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from engine.core.types import EventKind
from engine.storage.sqlite import (
    _ensure_utc, engagements_table, events_table, mailbox_checks, mailboxes_table,
    monitored_receipt, prospects_table, reply_monitors as monitors, users_table,
)

HEARTBEAT = "reply_worker_at"
t, m, u = monitors.c, mailboxes_table.c, users_table.c
active = ("active", "warming")


def now():
    return datetime.now(timezone.utc)


def heartbeat(store):
    try:
        stamp = datetime.fromisoformat(store.get_kv(HEARTBEAT) or "")
        if stamp.tzinfo and 0 <= (now() - stamp).total_seconds() < 180:
            return stamp.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        pass
    return None


def _authorized():
    return (select(monitors)
            .join(mailboxes_table, (t.mailbox_id == m.id) & (t.user_id == m.user_id) & (t.tenant_id == m.tenant_id))
            .join(users_table, (t.user_id == u.id) & (t.tenant_id == u.tenant_id))
            .where(u.role == "owner", u.is_active.is_(True), m.provider == "gmail", m.status.in_(active)))


def generation(store, mailbox_id):
    with store._holder.conn() as c:
        return c.scalar(_authorized().where(m.id == mailbox_id).with_only_columns(t.generation))


def set_enabled(store, mailbox, user, enabled):
    with store._holder.conn() as c:
        if c.dialect.name == "sqlite" and not c.connection.driver_connection.in_transaction:
            c.exec_driver_sql("BEGIN IMMEDIATE")
        if not c.scalar(select(m.id).join(users_table, (m.user_id == u.id) & (m.tenant_id == u.tenant_id)).where(
                m.id == mailbox.id, m.user_id == user.user_id, m.tenant_id == user.tenant_id,
                u.role == "owner", u.is_active.is_(True), m.provider == "gmail",
                m.status.in_(active) if enabled else m.status != "revoked",
        ).with_for_update()):
            return False
        if enabled:
            insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
            c.execute(insert(monitors).values(
                tenant_id=user.tenant_id, user_id=user.user_id, mailbox_id=mailbox.id,
                enabled_at=now(), generation=uuid4().hex,
            ).on_conflict_do_nothing(index_elements=["mailbox_id"]))
        else:
            c.execute(monitors.delete().where(t.mailbox_id == mailbox.id, t.tenant_id == user.tenant_id))
        return True


def _test(tenant_id, user_id):
    ch = mailbox_checks.c
    return (select(mailbox_checks).where(ch.tenant_id == tenant_id, ch.user_id == user_id)
            .order_by(ch.day.desc()).limit(1))


def _complete(row):
    return bool(row and row.state in {"cancelled", "replied", "review"} and row.thread_id
                and row.reply_id and row.message_id and row.reply_id != row.message_id)


def summaries(store, user, boxes):
    if not user.is_owner() or not boxes:
        return {}
    owned = {b.id for b in boxes if b.user_id == user.user_id and b.provider == "gmail" and b.status != "revoked"}
    if not owned:
        return {}
    e, a, p = events_table.c, engagements_table.c, prospects_table.c
    mid = e.payload["mailbox_id"].as_string()
    tid = e.payload["gmail_thread_id"].as_string()
    stats = (select(mid, func.count(func.distinct(tid))).select_from(events_table)
             .join(engagements_table, a.id == e.engagement_id)
             .join(prospects_table, (p.id == e.prospect_id) & (p.engagement_id == a.id))
             .where(a.tenant_id == user.tenant_id, a.status == "active", mid.in_(owned),
                    monitored_receipt()).group_by(mid))
    beat = heartbeat(store)
    with store._holder.conn() as c:
        rows = {r.mailbox_id: r for r in c.execute(_authorized().where(
            t.tenant_id == user.tenant_id, t.user_id == user.user_id))}
        counts = dict(c.execute(stats).all())
        test = c.execute(_test(user.tenant_id, user.user_id)).first()
    result = {}
    for key in owned:
        row = rows.get(key)
        summary = dict(sender_owned=True, enabled=bool(row), worker_at=beat, threads=counts.get(key, 0),
                       can_check=bool(_complete(test) and test.sender_id == key))
        for field in ("enabled_at", "last_success", "last_attempt", "proof_at"):
            stamp = getattr(row, field, None)
            summary[field] = _ensure_utc(stamp).isoformat() if stamp else None
        for field in ("outcome", "reads", "replies", "proof_state"):
            summary[field] = getattr(row, field, None)
        result[key] = summary
    return result


def record_pass(store, mailbox_id, version, outcome, reads=0, replies=0):
    """A heartbeat or an empty candidate list can never confer a successful read."""
    values = dict(last_attempt=now(), outcome=outcome, reads=reads, replies=replies)
    if outcome == "checked" and reads:
        values["last_success"] = values["last_attempt"]
    with store._holder.conn() as c:
        c.execute(monitors.update().where(t.mailbox_id == mailbox_id, t.generation == version).values(**values))


def request_check(store, mailbox, user):
    with store._holder.conn() as c:
        test = c.execute(_test(user.tenant_id, user.user_id)).first()
        if not _complete(test) or test.sender_id != mailbox.id:
            return False
        return c.execute(monitors.update().where(
            t.mailbox_id == mailbox.id, t.user_id == user.user_id, t.tenant_id == user.tenant_id,
            or_(t.proof_at.is_(None), t.proof_at < now() - timedelta(minutes=5)),
        ).values(proof_check=test.id, proof_state="requested", proof_at=now())).rowcount == 1


def claim_check(store):
    """Process one explicit readback at a time. Never pick up an expired request."""
    cutoff = now() - timedelta(minutes=5)
    with store._holder.conn() as c:
        c.execute(monitors.update().where(
            t.proof_state.in_(("requested", "checking")), t.proof_at < cutoff,
        ).values(proof_state="expired"))
        row = c.execute(_authorized().where(t.proof_state == "requested", t.proof_at >= cutoff)
                        .order_by(t.proof_at).limit(1)).first()
        if not row:
            return None
        won = c.execute(monitors.update().where(
            t.mailbox_id == row.mailbox_id, t.generation == row.generation,
            t.proof_at == row.proof_at, t.proof_state == "requested",
        ).values(proof_state="checking")).rowcount
        if won:
            return row, c.execute(_test(row.tenant_id, row.user_id)).first()
    return None


def verify_check(store):
    """Re-read only the IDs in an already confirmed test thread. No content, draft or side effects."""
    from engine.adapters.db_token_store import DbTokenStore
    from engine.services.mailbox_check import _gmail
    work = claim_check(store)
    if not work:
        return "idle"
    row, test = work
    status = "unverified"
    try:
        sender = store.get_mailbox(row.mailbox_id)
        if (_complete(test) and test.id == row.proof_check and test.sender_id == row.mailbox_id
                and sender and sender.status in active and generation(store, sender.id) == row.generation):
            creds = DbTokenStore(store=store, mailbox_id=sender.id, read_only=True).load()
            google = _gmail(creds, sender)
            result = google.users().threads().get(
                userId="me", id=test.thread_id, format="minimal", fields="id,messages(id)",
            ).execute()
            if (result.get("id") == test.thread_id
                    and {test.message_id, test.reply_id} <= {r.get("id") for r in result.get("messages", [])}):
                status = "matched"
    except Exception:
        # No provider payload or Google identifiers in job results or logs.
        status = "unverified"
    with store._holder.conn() as c:
        applied = c.execute(monitors.update().where(
            t.mailbox_id == row.mailbox_id, t.generation == row.generation, t.proof_state == "checking",
            t.proof_check == row.proof_check, t.proof_at == row.proof_at,
        ).values(proof_state=status, proof_at=now())).rowcount
    return status if applied else "cancelled"


def accepted_messages(store, campaign, prospect, mailbox_id, thread_id):
    """Return provider receipts bound to this person, campaign, mailbox and thread."""
    e = events_table.c
    message = e.payload["gmail_message_id"].as_string()
    with store._holder.conn() as c:
        return set(c.scalars(select(message).where(
            e.engagement_id == campaign, e.prospect_id == prospect, e.kind == EventKind.EMAIL_SENT.value,
            e.payload["mailbox_id"].as_string() == mailbox_id, e.payload["gmail_thread_id"].as_string() == thread_id,
            message != "",
        )))
