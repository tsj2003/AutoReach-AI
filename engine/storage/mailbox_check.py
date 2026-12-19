"""Atomic transitions for an owner's mailbox check. No Google calls under a SQL lock."""
from datetime import datetime, timezone
from hashlib import sha256

from sqlalchemy import func, select

from engine.policies.rate_limiter import RateLimitDecision
from engine.storage.sqlite import (
    check_scope, delivery_reservations, mailbox_checks as checks, mailboxes_table,
    prospects_table, suppression_scope, suppressions_table, tenants_table, users_table,
)


# These states may already have an external effect. Do not replace their evidence
# at midnight. A confirmed test email can remain available for a later reply.
HELD = {"sending", "unknown", "booking", "calendar_unknown", "invited", "cancelling", "classifying"}


def pair_digest(sender, recipient):
    return sha256("\n".join((sender.email_address.lower(), recipient.email_address.lower())).encode()).hexdigest()


class CheckStorage:
    def __init__(self, store, user):
        self.store = store
        self.user = user
        self.tenant = user.tenant_id
        self.scope = check_scope(self.tenant)

    def _latest(self, c):
        t = checks.c
        return c.execute(select(checks).where(t.tenant_id == self.tenant)
                         .order_by(t.day.desc()).limit(1)).mappings().first()

    def latest(self):
        with self.store._holder.conn() as c:
            row = self._latest(c)
            return dict(row) if row and row["user_id"] == self.user.user_id else None

    def _blocked(self, c, address):
        p, s = prospects_table.c, suppressions_table.c
        held = select(p.id).where(
            p.tenant_id == self.tenant, func.lower(func.trim(p.email)) == address,
            p.status.in_(("unsubscribed", "bounced", "delivery_review", "dead")),
        ).exists()
        stop = select(s.address).where(s.scope == suppression_scope("", self.tenant), s.address == address).exists()
        return c.scalar(select(held | stop))

    def _lock_workspace(self, c):
        if c.dialect.name == "sqlite" and not c.connection.driver_connection.in_transaction:
            c.exec_driver_sql("BEGIN IMMEDIATE")
        t, u = tenants_table.c, users_table.c
        if not c.scalar(select(t.id).where(t.id == self.tenant).with_for_update()):
            return False
        return bool(c.scalar(select(u.id).where(u.id == self.user.user_id, u.tenant_id == self.tenant,
                                                u.role == "owner", u.is_active.is_(True)).with_for_update()))

    def _eligible(self, c, sender, recipient):
        m = mailboxes_table.c
        rows = c.execute(select(
            m.id, m.email_address, m.status, m.last_send_reset, m.created_at, m.warmup_day,
            m.max_emails_per_day, m.emails_sent_today,
        ).where(
            m.id.in_([sender.id, recipient.id]), m.provider == "gmail", m.tenant_id == self.tenant,
            m.user_id == self.user.user_id, m.status.in_(("active", "paused")),
        ).order_by(m.id).with_for_update())
        boxes = {r.id: r for r in rows}
        if (len(boxes) != 2 or boxes[sender.id].status != "active"
                or boxes[sender.id].email_address != sender.email_address
                or boxes[recipient.id].email_address != recipient.email_address
                or self._blocked(c, recipient.email_address.strip().lower())):
            return None
        return boxes[sender.id]

    def reserve(self, job_id, day, sender, recipient):
        with self.store._holder.conn() as c:
            if not self._lock_workspace(c):
                return RateLimitDecision(False, "Only the current workspace owner can run this check.")
            now = datetime.now(timezone.utc)
            if day != now.date().isoformat():
                return RateLimitDecision(False, "Refresh the page before starting today's check.")
            latest = self._latest(c)
            if latest and (latest["day"] >= day or latest["state"] in HELD):
                return RateLimitDecision(False, "A check already exists. Refresh to see its result.")
            mb = self._eligible(c, sender, recipient)
            if not mb:
                return RateLimitDecision(False, "Check both connections and recipient eligibility.")
            if self.store._workspace_limit_reached(c, self.tenant, now):
                return RateLimitDecision(False, "Workspace daily send cap reached.")
            if not self.store._take_mailbox_slot(c, mb, now):
                return RateLimitDecision(False, "Mailbox daily send cap reached.")
            c.execute(checks.insert().values(
                id=job_id, tenant_id=self.tenant, user_id=self.user.user_id, day=day, state="sending",
                sender_id=sender.id, recipient_id=recipient.id, pair_digest=pair_digest(sender, recipient),
                created_at=now, updated_at=now,
            ))
            c.execute(delivery_reservations.insert().values(
                job_id=job_id, engagement_id=self.scope, mailbox_id=sender.id, outcome="running", created_at=now,
            ))
            return RateLimitDecision(True, "ok")

    def advance(self, check_id, expected, state, *, pair=None, **values):
        """Compare and swap. Only the current check can obtain a new external action."""
        t = checks.c
        with self.store._holder.conn() as c:
            if not self._lock_workspace(c):
                return False
            row = self._latest(c)
            if (not row or row["id"] != check_id or row["user_id"] != self.user.user_id
                    or row["state"] != expected):
                return False
            if pair and (row["pair_digest"] != pair_digest(*pair) or not self._eligible(c, *pair)):
                return False
            return c.execute(checks.update().where(
                t.tenant_id == self.tenant, t.id == check_id, t.user_id == self.user.user_id, t.state == expected,
            ).values(state=state, updated_at=datetime.now(timezone.utc), **values)).rowcount == 1
