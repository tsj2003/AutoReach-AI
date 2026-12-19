"""Workspace review cursors on a bounded, shared, public Himalayas first page."""
from __future__ import annotations

import time
from contextlib import contextmanager
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from cockpit.services.hiring import HOUR, TOPICS, HiringUnavailable, feed
from engine.storage.sqlite import hiring_channels as channels, hiring_watches as watches

c, w = channels.c, watches.c
HEARTBEAT = "hiring_worker_at"
MAX_ROWS = 120


@contextmanager
def _write(store):
    with store._holder.conn() as db:
        if db.dialect.name == "sqlite" and not db.connection.driver_connection.in_transaction:
            db.exec_driver_sql("BEGIN IMMEDIATE")
        yield db


def read(store, tenant_id, *, now=None):
    now = int(time.time()) if now is None else now
    stamp = int(store.get_kv(HEARTBEAT) or 0)
    stmt = (select(channels, w.generation, w.reviewed, w.started)
            .join(watches, c.role == w.role).where(w.tenant_id == tenant_id).order_by(c.role))
    result = []
    with store._holder.conn() as db:
        for row in db.execute(stmt).mappings():
            pending = [item for item in row["items"] if item["expires"] > now
                       and row["reviewed"] >= 0 and item["revision"] > row["reviewed"]]
            result.append({
                "role": row["role"], "generation": row["generation"], "revision": row["revision"],
                "ready": row["reviewed"] >= 0, "started": row["started"], "changes": pending,
                "checked": row["checked"] or None, "retrying": bool(row["failed"]),
                "delayed": now - (row["checked"] or row["started"]) > HOUR + 900,
                "truncated": 0 <= row["reviewed"] < row["floor"],
            })
    return {"online": stamp > 0 and 0 <= now - stamp < 180, "watches": result}


def change(store, tenant_id, role, action, generation=None, revision=None, *, now=None):
    if role not in TOPICS or action not in {"start", "review", "stop"} or not tenant_id:
        raise ValueError("Invalid hiring watch.")
    now = int(time.time()) if now is None else now
    with _write(store) as db:
        insert = sqlite_insert if db.dialect.name == "sqlite" else pg_insert
        if action == "start":
            db.execute(insert(channels).values(role=role).on_conflict_do_nothing())
        channel = db.execute(select(channels).where(c.role == role).with_for_update()).mappings().first()
        if not channel:
            return False
        if action == "start":
            recent = channel["checked"] and 0 <= now - channel["checked"] < HOUR and not channel["failed"]
            # The first good page is a baseline. A retried click cannot mark unread changes as reviewed.
            db.execute(insert(watches).values(
                tenant_id=tenant_id, role=role, generation=uuid4().hex, started=now,
                reviewed=channel["revision"] if recent else -1,
            ).on_conflict_do_nothing())
            return True
        where = (w.tenant_id == tenant_id) & (w.role == role) & (w.generation == generation)
        if action == "review":
            if revision != channel["revision"]:
                return False
            return db.execute(watches.update().where(where, w.reviewed >= 0).values(reviewed=revision)).rowcount == 1
        if not db.execute(watches.delete().where(where)).rowcount:
            return False
        if not db.scalar(select(w.role).where(w.role == role).limit(1)):
            db.execute(channels.delete().where(c.role == role))
        return True


def _claim(store, now):
    with _write(store) as db:
        role = db.scalar(select(c.role).where(c.due <= now, c.role.in_(TOPICS))
                         .order_by(c.due, c.role).limit(1).with_for_update(skip_locked=True))
        if not role:
            return None
        token = uuid4().hex
        db.execute(channels.update().where(c.role == role).values(lease=token, due=now + 120))
        return role, token


def _merge(row, page, now):
    revision = row["revision"] + 1
    # Returning to the first page with an unchanged timestamp isn't a new event.
    known = {item["url"]: item for item in row["items"] if item["expires"] > now}
    employers = {item["key"] for item in known.values()}
    changed = 0
    for raw in page["items"]:
        if raw["expires"] <= now:
            continue
        item = {**raw, "topics": raw["topics"][:8], "locations": raw["locations"][:12]}
        previous = known.get(item["url"])
        if previous and previous["updated"] >= item["updated"]:
            if previous["updated"] == item["updated"]:
                known[item["url"]] = {**previous, **item}
            continue
        reason = "Listing updated" if previous else (
            "Another listing" if item["key"] in employers else "First seen in this watch")
        known[item["url"]] = {**item, "revision": revision, "reason": reason, "seen": now}
        changed += 1
    items = sorted(known.values(), key=lambda i: (i["revision"], i["updated"]), reverse=True)
    floor = max([row["floor"], *(i["revision"] for i in items[MAX_ROWS:])])
    return items[:MAX_ROWS], floor, revision, changed if row["revision"] else 0


def run_one(store, *, source=feed, clock=time.time):
    """No tenant-specific fields enter the HTTP request or the Celery task result."""
    now = int(clock())
    store.set_kv(HEARTBEAT, str(now))
    claim = _claim(store, now)
    if not claim:
        return {"state": "idle"}
    role, token = claim
    # Never hold a database transaction across an HTTP request.
    try:
        page = source.page(role, 1)
        delay = max(300, page.get("retry_after", 0)) if page["stale"] else 0
    except HiringUnavailable as exc:
        delay = max(300, exc.retry_after)
        page = None
    now = int(clock())
    with _write(store) as db:
        where = (c.role == role) & (c.lease == token) & (c.due > now)
        row = db.execute(select(channels).where(where).with_for_update()).mappings().first()
        if not row:
            return {"state": "superseded"}
        if delay or not page or not row["checked"] < page["checked"] <= now or now - page["checked"] >= HOUR:
            db.execute(channels.update().where(where).values(
                failed=now, due=now + max(300, delay), lease=None,
                items=[item for item in row["items"] if item["expires"] > now],
            ))
            return {"state": "retry"}
        items, floor, revision, changed = _merge(row, page, now)
        db.execute(channels.update().where(where).values(
            checked=page["checked"], due=page["checked"] + HOUR, failed=0, lease=None,
            items=items, floor=floor, revision=revision,
        ))
        db.execute(watches.update().where(w.role == role, w.reviewed == -1).values(reviewed=revision))
        return {"state": "checked", "changes": changed}
