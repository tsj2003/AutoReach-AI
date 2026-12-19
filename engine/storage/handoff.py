"""Stream a consistent, portable campaign record without exporting mailbox contents.

Each row is encoded once. The manifest at the end lets the client verify counts
and detect partial downloads independently of this service. Hashes are for
integrity checks, not signatures or proof of inbox delivery.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Iterator

from sqlalchemy import Engine, func, literal, select

from engine.storage.sqlite import (
    audience_confirmations, delivery_reservations, engagements_table, events_table, jobs_table,
    meetings_table, prospects_table, replies_table, suppression_scope, suppressions_table,
)


def _encode(row: dict) -> bytes:
    def timestamp(value):
        if not isinstance(value, datetime):
            raise TypeError(type(value).__name__)
        stamp = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc).isoformat()

    return json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=timestamp).encode()


def _sections(campaign_id: str, tenant_id: str):
    c, p, s = engagements_table.c, prospects_table.c, suppressions_table.c
    j, e, m = jobs_table.c, events_table.c, meetings_table.c
    r, d = replies_table.c, delivery_reservations.c
    contacts = (p.engagement_id == campaign_id) & (p.tenant_id == tenant_id)
    yield "campaign", select(
        c.id, c.customer_name, c.offer, c.icp_description, c.status, c.created_at,
        literal(datetime.now(timezone.utc)).label("exported_at"),
        c.monthly_budget_cents, c.monthly_meeting_target, c.price_per_outcome_cents,
    ).where(c.id == campaign_id, c.tenant_id == tenant_id)
    address = func.lower(func.trim(p.email))
    a = audience_confirmations.c
    confirmations = prospects_table.outerjoin(audience_confirmations, (
        (a.engagement_id == campaign_id) & (a.prospect_id == p.id) & (a.email == address)
    ))
    yield "contacts", select(
        p.id, p.full_name, p.company, p.title, p.email, p.status, p.created_at,
        a.confirmed_at.label("operator_confirmed_at"), a.event_id.label("confirmation_event_id"),
    ).select_from(confirmations).where(contacts).order_by(p.id)
    opt_out = prospects_table.outerjoin(suppressions_table, (
        (s.scope == suppression_scope(campaign_id, tenant_id)) & (s.address == address)
    ))
    yield "suppressions", select(
        p.id.label("prospect_id"), address.label("email"), s.created_at.label("observed_at"),
    ).select_from(opt_out).where(
        contacts, (p.status == "unsubscribed") | s.address.is_not(None),
    ).order_by(p.id)
    yield "jobs", select(
        j.id, j.prospect_id, j.kind, j.state, j.attempt, j.scheduled_for, j.updated_at,
        j.payload["step"].as_integer().label("step"),
        j.result["dry_run"].as_boolean().label("preview"),
        j.result["sent"].as_boolean().label("reported_sent"),
        d.outcome.label("provider_outcome"),
    ).select_from(jobs_table.outerjoin(delivery_reservations, d.job_id == j.id)).where(
        j.engagement_id == campaign_id,
    ).order_by(j.created_at, j.id)
    yield "events", select(
        e.id, e.job_id, e.prospect_id, e.kind, e.occurred_at,
    ).where(e.engagement_id == campaign_id).order_by(e.occurred_at, e.id)
    yield "replies", select(
        r.id, r.prospect_id, r.status, r.received_at,
    ).where(r.engagement_id == campaign_id).order_by(r.received_at, r.id)
    yield "meetings", select(
        m.id, m.prospect_id, m.status, m.scheduled_for, m.booked_at,
    ).where(m.engagement_id == campaign_id).order_by(m.booked_at, m.id)


def stream_snapshot(engine: Engine, campaign_id: str, tenant_id: str) -> Iterator[bytes]:
    with engine.connect() as connection:
        if connection.dialect.name == "postgresql":
            connection = connection.execution_options(isolation_level="REPEATABLE READ")
        with connection.begin():
            if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
                connection.exec_driver_sql("BEGIN")
            if connection.dialect.name == "postgresql":
                # A download consumes the entire cursor. Planning for a small first
                # page can make a fresh suppression table repeat work per contact.
                connection.exec_driver_sql("SET LOCAL cursor_tuple_fraction = 1.0")
            manifest = {}
            buffer = bytearray(b'{"format":"attainly.campaign.v1"')
            for name, query in _sections(campaign_id, tenant_id):
                buffer.extend(f',"{name}":['.encode())
                digest = hashlib.sha256()
                count = 0
                with connection.execution_options(yield_per=500).execute(query) as result:
                    for row in result.mappings():
                        data = _encode(dict(row))
                        digest.update(data + b"\n")
                        if count:
                            buffer.append(44)
                        buffer.extend(data)
                        count += 1
                        if len(buffer) >= 64 * 1024:
                            yield bytes(buffer)
                            buffer.clear()
                if name == "campaign" and count != 1:
                    raise ValueError("Campaign is no longer available.")
                buffer.append(93)
                manifest[name] = {"rows": count, "sha256": digest.hexdigest()}
            buffer.extend(b',"manifest":' + _encode(manifest) + b"}\n")
            yield bytes(buffer)
