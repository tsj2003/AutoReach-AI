"""Transaction and attribution for reviewed market experiments. No schema change."""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager

from sqlalchemy import Connection, select

from engine.core.types import JobKind
from engine.policies.plan_limits import CampaignLimitExceeded
from engine.storage.sqlite import (
    SqliteEventSink, SqliteStore, delivery_reservations, jobs_table,
    meetings_table, prospects_table, replies_table, tenants_table,
)


class MarketMissing(Exception):
    """The requested campaign is outside the active workspace."""


class _Bound:
    """Reuse the caller's transaction without global state or nested commits."""
    def __init__(self, conn: Connection):
        self.connection = conn

    @contextmanager
    def conn(self):
        yield self.connection


@contextmanager
def market_write(store: SqliteStore, tenant_id: str, campaign_id: str):
    """Lock in the same order as audience activation. New IDs serialize on their tenant."""
    with store._campaign_write(campaign_id) as (conn, owner):
        if owner is not None and owner != tenant_id:
            raise MarketMissing()
        if owner is None:
            tenant = conn.scalar(select(tenants_table.c.id).where(
                tenants_table.c.id == tenant_id
            ).with_for_update())
            if not tenant:
                raise CampaignLimitExceeded("Workspace no longer available.")
        bound = _Bound(conn)
        yield SqliteStore(bound), SqliteEventSink(bound)


def market_report(store: SqliteStore, tenant_id: str, engagement):
    """Count distinct linked contacts per stage, never inferred from names or domains."""
    market = engagement.metadata.get("market") or {}
    if not market:
        return None
    campaign_id = engagement.id
    p, j, d, r, m = (t.c for t in (
        prospects_table, jobs_table, delivery_reservations, replies_table, meetings_table,
    ))
    identity = p.research["market_key"].as_string()
    stages = {
        "accepted": select(j.prospect_id).select_from(jobs_table.join(delivery_reservations, d.job_id == j.id))
        .where(j.engagement_id == campaign_id, d.engagement_id == campaign_id,
               j.kind == JobKind.EMAIL_SEND.value, d.outcome == "accepted"),
        "replies": select(r.prospect_id).where(
            r.engagement_id == campaign_id,
            r.classification.in_(("interested", "not_interested", "referral", "objection")),
        ),
        "interested": select(r.prospect_id).where(r.engagement_id == campaign_id, r.classification == "interested"),
        "meetings": select(m.prospect_id).where(
            m.engagement_id == campaign_id, m.status.in_(("booked", "qualified")),
        ),
    }
    # IN subqueries keep one row per contact even after multiple sends, replies and meetings.
    stmt = select(identity.label("company"), p.status, *(
        p.id.in_(query).label(stage) for stage, query in stages.items()
    )).where(p.tenant_id == tenant_id, p.engagement_id == campaign_id, identity.is_not(None))
    totals = defaultdict(lambda: dict(companies=0, contacts=0, opt_outs=0, **dict.fromkeys(stages, 0)))
    companies = {a["key"]: {**a, "contacts": 0, "opt_outs": 0} for a in market["accounts"]}
    for a in companies.values():
        totals[a["segment"]]["companies"] += 1
    with store._holder.conn() as conn:
        for row in conn.execute(stmt).mappings():
            account = companies.get(row["company"])
            if not account:
                continue
            group = totals[account["segment"]]
            for bucket in (account, group):
                bucket["contacts"] += 1
                bucket["opt_outs"] += int(row["status"] == "unsubscribed")
            for stage in stages:
                group[stage] += int(bool(row[stage]))
    return {"accounts": list(companies.values()),
            "segments": [{"name": label, **counts} for label, counts in totals.items()]}
