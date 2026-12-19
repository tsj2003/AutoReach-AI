"""Measurement only. No campaigns, mailbox access, invitations or payment changes."""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from engine.storage.sqlite import (
    _ensure_utc, pilot_requests, placement_panels as panels, placement_slots as slots, tenants_table, users_table,
)

PROVIDERS = ("gmail", "workspace", "outlook", "microsoft365", "other")
FOLDERS = ("inbox", "secondary", "spam", "elsewhere", "missing")
OFFER = "agency-handoff-750-usd-v1"
p, s = panels.c, slots.c


class CannotRecord(ValueError):
    pass


def now():
    return datetime.now(timezone.utc)


def iso(value):
    return _ensure_utc(value).isoformat() if value else None


@contextmanager
def _write(store):
    with store._holder.conn() as db:
        if db.dialect.name == "sqlite" and not db.connection.driver_connection.in_transaction:
            db.exec_driver_sql("BEGIN IMMEDIATE")
        yield db


def _breakdown(observations):
    totals = Counter(item.folder for item in observations)
    n = len(observations)
    any_inbox = totals["inbox"] + totals["secondary"]
    return {
        "planned": n, "reported": n - totals[None], "unreported": totals[None],
        "inbox_min": any_inbox, "inbox_max": any_inbox + totals[None],
        **{key: totals[key] for key in FOLDERS},
    }


def panel_history(store, tenant, *, at=None):
    at = at or now()
    with store._holder.conn() as db:
        # A single read gives one snapshot of the denominator and responses.
        query = (select(p.id, p.label, p.created_at, p.expires_at, p.closed_at,
                        s.id.label("slot"), s.number, s.provider, s.folder, s.reported_at)
                 .select_from(panels.join(slots, s.panel_id == p.id))
                 .where(p.tenant_id == tenant).order_by(p.created_at.desc(), p.id, s.number))
        groups = defaultdict(list)
        for row in db.execute(query):
            groups[row.id].append(row)
    result = []
    for key, entries in groups.items():
        first = entries[0]
        live = not first.closed_at and _ensure_utc(first.expires_at) > at
        by_provider = defaultdict(list)
        for record in entries:
            by_provider[record.provider].append(record)
        result.append({
            "id": key, "label": first.label, "created_at": iso(first.created_at),
            "expires_at": iso(first.expires_at), "closed_at": iso(first.closed_at), "open": live,
            "totals": _breakdown(entries),
            "providers": [{"provider": name, **_breakdown(group)} for name, group in by_provider.items()],
            "slots": [{"number": row.number, "provider": row.provider, "folder": row.folder,
                       "reported_at": iso(row.reported_at), "link": row.slot if live and not row.folder else None}
                      for row in entries],
        })
    return result


def open_panel(store, tenant, label, counts):
    if (any(key not in PROVIDERS or type(n) is not int or n < 0 for key, n in counts.items())
            or not 1 <= sum(counts.values()) <= 50):
        raise CannotRecord("Choose between 1 and 50 consenting mailboxes.")
    label = label.lower()
    with _write(store) as db:
        if not db.scalar(select(tenants_table.c.id).where(tenants_table.c.id == tenant).with_for_update()):
            raise CannotRecord("This workspace is unavailable.")
        existing = db.scalar(select(p.id).where(p.tenant_id == tenant, p.label == label))
        if existing:
            expected = Counter({k: v for k, v in counts.items() if v})
            if Counter(db.scalars(select(s.provider).where(s.panel_id == existing))) == expected:
                return existing
            raise CannotRecord("This reference already belongs to a different panel. Choose a new reference.")
        # Keep response size and one-off survey volume bounded in the pilot.
        if db.scalar(select(func.count()).select_from(panels).where(p.tenant_id == tenant)) >= 50:
            raise CannotRecord("This workspace has reached the pilot limit of 50 panels.")
        panel_id = uuid4().hex
        at = now()
        db.execute(panels.insert().values(id=panel_id, tenant_id=tenant, label=label,
                                        created_at=at, expires_at=at + timedelta(days=7)))
        providers = [provider for provider in PROVIDERS for _ in range(counts.get(provider, 0))]
        db.execute(slots.insert(), [
            dict(id=uuid4().hex, panel_id=panel_id, number=number, provider=provider)
            for number, provider in enumerate(providers, start=1)
        ])
        return panel_id


def close_panel(store, tenant, panel_id):
    with _write(store) as db:
        row = db.execute(select(p.closed_at).where(p.id == panel_id, p.tenant_id == tenant).with_for_update()).first()
        if not row:
            return False
        if not row.closed_at:
            db.execute(panels.update().where(p.id == panel_id).values(closed_at=now()))
        return True


def observe(store, code, provider, folder):
    if provider not in PROVIDERS or folder not in FOLDERS:
        return False
    with _write(store) as db:
        # Serialize with panel closure. A repeated response can't overwrite a folder.
        target = db.scalar(select(s.panel_id).where(s.id == code, s.provider == provider))
        if not target:
            return False
        row = db.execute(select(p.expires_at, p.closed_at).where(p.id == target).with_for_update()).first()
        at = now()
        if not row or row.closed_at or _ensure_utc(row.expires_at) <= at:
            return False
        return db.execute(slots.update().where(s.id == code, s.panel_id == target, s.folder.is_(None))
                          .values(folder=folder, reported_at=at)).rowcount == 1


def pilot_status(store, user):
    t = pilot_requests.c
    with store._holder.conn() as db:
        at = db.scalar(select(t.requested_at).where(
            t.tenant_id == user.tenant_id, t.user_id == user.user_id, t.offer == OFFER))
    return {"requested_at": iso(at), "offer": OFFER}


def pilot_interest(store, user, interested):
    with _write(store) as db:
        t = pilot_requests.c
        if interested:
            insert = sqlite_insert if db.dialect.name == "sqlite" else pg_insert
            db.execute(insert(pilot_requests).values(
                tenant_id=user.tenant_id, user_id=user.user_id, offer=OFFER, requested_at=now(),
            ).on_conflict_do_nothing())
        else:
            db.execute(pilot_requests.delete().where(t.tenant_id == user.tenant_id, t.user_id == user.user_id))
    return pilot_status(store, user)


def current_requests(store, *, contacts=False):
    """Server operator only, no cross-workspace HTTP route. Exclude inactive accounts."""
    with store._holder.conn() as db:
        return read_requests(db, contacts=contacts)


def read_requests(db, *, contacts=False):
    t, u = pilot_requests.c, users_table.c
    query = (select(t.requested_at, t.offer).join(users_table, (u.id == t.user_id) & (u.tenant_id == t.tenant_id))
             .where(u.is_active.is_(True), u.role == "owner", t.offer == OFFER))
    if contacts:
        return [{"requested_at": iso(r.requested_at), "offer": r.offer, "email": r.email}
                for r in db.execute(query.add_columns(u.email).order_by(t.requested_at))]
    return db.scalar(select(func.count()).select_from(query.subquery()))


def request_removal(store, user, *, create=False):
    """Record only a request for human review, independently of sales interest."""
    from engine.storage.sqlite import removal_requests as table
    t = table.c
    with store._holder.conn() as db:
        if create:
            insert = sqlite_insert if db.dialect.name == "sqlite" else pg_insert
            db.execute(insert(table).values(tenant_id=user.tenant_id, user_id=user.user_id,
                                            requested_at=now()).on_conflict_do_nothing())
        stamp = db.scalar(select(t.requested_at).where(t.tenant_id == user.tenant_id, t.user_id == user.user_id))
    return {"requested_at": iso(stamp)}


def read_removals(db, *, contacts=False):
    """Keep the review visible even after deactivation. No data deletion by this reader."""
    from engine.storage.sqlite import removal_requests as table
    t, u = table.c, users_table.c
    if not contacts:
        return db.scalar(select(func.count()).select_from(table))
    query = (select(t.requested_at, t.tenant_id, t.user_id, u.email)
             .outerjoin(users_table, (u.id == t.user_id) & (u.tenant_id == t.tenant_id))
             .order_by(t.requested_at))
    return [{"requested_at": iso(row.requested_at), "email": row.email, "workspace": row.tenant_id,
             "account": row.user_id} for row in db.execute(query)]
