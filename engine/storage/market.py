"""Transaction and attribution for reviewed market experiments. No schema change."""
from __future__ import annotations

from collections import Counter, defaultdict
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


def previous_touches(store, campaign_id, person_id):
    """Distinct campaign sends with their provider receipts. Inbox replies are separate."""
    from engine.core.types import EventKind
    from engine.storage.sqlite import events_table
    j, d, e = jobs_table.c, delivery_reservations.c, events_table.c
    stmt = (select(j.id, d.mailbox_id, e.payload).select_from(jobs_table)
            .join(delivery_reservations, (d.job_id == j.id) & (d.engagement_id == j.engagement_id))
            .outerjoin(events_table, (e.job_id == j.id) & (e.engagement_id == j.engagement_id)
                       & (e.prospect_id == j.prospect_id) & (e.kind == EventKind.EMAIL_SENT.value))
            .where(j.engagement_id == campaign_id, j.prospect_id == person_id, j.kind == JobKind.EMAIL_SEND.value,
                   d.outcome == "accepted"))
    with store._holder.conn() as c:
        return c.execute(stmt).all()


def workspace_results(store, tenant_id):
    """One row per distinct email within a source and segment. Never return contact identities."""
    from sqlalchemy import func
    from engine.storage.sqlite import engagements_table

    a, p, j, d, r, m = (table.c for table in (
        engagements_table, prospects_table, jobs_table, delivery_reservations, replies_table, meetings_table))
    # The timestamp here is the start of an attempt ultimately accepted by the provider.
    sent = (select(j.engagement_id.label("cid"), j.prospect_id.label("pid"),
                   func.min(d.created_at).label("start"), func.count().label("sends"))
            .select_from(jobs_table.join(delivery_reservations, (d.job_id == j.id) &
                                         (d.engagement_id == j.engagement_id)))
            .join(engagements_table, a.id == j.engagement_id)
            .where(a.tenant_id == tenant_id, j.kind == JobKind.EMAIL_SEND.value, d.outcome == "accepted")
            .group_by(j.engagement_id, j.prospect_id).subquery())
    v = sent.c
    reply = select(r.id).where(r.engagement_id == p.engagement_id, r.prospect_id == p.id, r.received_at >= v.start)
    meeting = select(m.id).where(m.engagement_id == p.engagement_id, m.prospect_id == p.id,
                                 m.booked_at >= v.start, m.status.in_(("booked", "qualified")))
    identity = p.research["market_key"].as_string()
    segment = p.research["market_segment"].as_string()
    stmt = (select(p.email, p.status, p.engagement_id, identity.label("company"), segment.label("segment"),
                   v.sends, reply.where(r.classification.in_(("interested", "objection", "not_interested",
                       "referral"))).exists().label("classified"),
                   reply.where(r.classification == "needs_review").exists().label("review"),
                   reply.where(r.classification == "interested").exists().label("interested"),
                   meeting.exists().label("meetings"), meeting.where(m.status == "qualified").exists().label("qualified"))
            .select_from(prospects_table.join(sent, (v.cid == p.engagement_id) & (v.pid == p.id)))
            .where(p.tenant_id == tenant_id, p.email.is_not(None), identity.is_not(None), segment.is_not(None)))
    stages = ("accepted", "classified", "review", "interested", "meetings", "qualified", "opt_outs")
    groups = defaultdict(lambda: {k: set() for k in (*stages, "campaigns")})
    sends = Counter()
    with store._holder.conn() as db:
        for row in db.execute(stmt).mappings():
            email = row["email"].casefold().strip()
            source = row["company"].partition(":")[0]
            if not email or source not in ("technology", "cordis", "hiring", "csv") or not row["segment"]:
                continue
            key = source, row["segment"]
            group = groups[key]
            sends[key] += row["sends"]
            group["campaigns"].add(row["engagement_id"])
            group["accepted"].add(email)
            if row["status"] == "unsubscribed":
                group["opt_outs"].add(email)
            for stage in stages[1:-1]:
                if row[stage]:
                    group[stage].add(email)
    return [{"source": source, "segment": label, "sends": sends[source, label],
             **{k: len(values) for k, values in groups[source, label].items()}}
            for source, label in sorted(groups)]
