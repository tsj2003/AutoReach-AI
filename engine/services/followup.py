"""Require fresh, sender-bound Gmail evidence at approval of a market follow-up."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from engine.adapters.db_token_store import DbTokenStore
from engine.services.inbound import address
from engine.storage.market import previous_touches


class FollowupHeld(Exception):
    pass


@dataclass
class PriorThreads:
    mailbox_id: str
    receipts: dict[str, set[str]]


def prior_threads(store, job):
    """Never take provider IDs, send history or the choice of sender from a draft."""
    rows = previous_touches(store, job.engagement_id, job.prospect_id)
    step = job.payload.get("step", 1)
    if not rows and step == 1:
        return None
    failure = FollowupHeld("Previous delivery couldn’t be confirmed. Review this contact in Gmail.")
    if type(step) is not int or len(rows) != step - 1 or not rows or len({r.id for r in rows}) != len(rows):
        raise failure
    sender = rows[0].mailbox_id
    threads = defaultdict(set)
    for row in rows:
        data = row.payload or {}
        thread, msg = data.get("gmail_thread_id"), data.get("gmail_message_id")
        if (not sender or row.mailbox_id != sender or data.get("mailbox_id") != sender or not thread or not msg
                or address(data.get("to")) != address(job.payload.get("to_email"))):
            raise failure
        threads[thread].add(msg)
    if sum(map(len, threads.values())) != len(rows):
        raise failure
    return PriorThreads(sender, dict(threads))


def verify_no_response(store, mailbox, prior):
    """Read only IDs, never a body. An extra, missing or unreadable message holds the send."""
    from engine.services.mailbox_check import _gmail
    if not mailbox or mailbox.id != prior.mailbox_id:
        raise FollowupHeld("The original sender is unavailable. Review this follow-up.")
    try:
        creds = DbTokenStore(store=store, mailbox_id=mailbox.id, read_only=True).load()
        google = _gmail(creds, mailbox)
        for thread, known in prior.receipts.items():
            response = google.users().threads().get(
                userId="me", id=thread, format="minimal", fields="id,messages(id)",
            ).execute()
            if response.get("id") != thread or {m.get("id") for m in response.get("messages", [])} != known:
                raise FollowupHeld("The Gmail conversation changed. Check replies before following up.")
    except FollowupHeld:
        raise
    except Exception:
        raise FollowupHeld("Couldn’t check the previous Gmail conversation. No follow-up sent.") from None
