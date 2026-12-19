"""Send approved inbox replies via tenant Gmail mailbox."""

from __future__ import annotations

import logging
import os
import re
from typing import Callable, Optional

from engine.adapters.db_token_store import DbTokenStore
from engine.adapters.email_gmail_real import RealGmailSendAdapter
from engine.core.state import JobState
from engine.core.types import Job, JobKind, Reply
from engine.runtime.contexts import DefaultAdapterContext

logger = logging.getLogger(__name__)


def reply_send_job_id(reply_id: str) -> str:
    """Deterministic job ID — retries must not double-send."""
    return f"reply_send_{reply_id}"


class ReplySender:
    """Send a human-approved reply through the tenant's active mailbox."""

    def __init__(self, *, store, events, ledger) -> None:
        self._store = store
        self._events = events
        self._ledger = ledger

    def send(self, reply: Reply, body: str, *, tenant_id: str) -> bool:
        if reply.status == "sent":
            logger.info("reply send skipped: already sent reply=%s", reply.id)
            return True

        job_id = reply_send_job_id(reply.id)
        existing = self._store.get_job(job_id)
        if existing is not None and existing.state == JobState.SUCCEEDED.value:
            logger.info("reply send skipped: job already succeeded reply=%s", reply.id)
            return existing.result.get("sent") is True and not existing.result.get("dry_run")
        if existing and (existing.state != JobState.FAILED.value or existing.result.get("delivery_unknown")):
            return False
        if not body.strip():
            return False
        if reply.status not in {"pending", "approved"} or reply.classification in {
            "do_not_contact", "unsubscribe", "out_of_office", "auto", "not_interested",
        }:
            return False
        prospect = self._store.get_prospect(reply.prospect_id)
        if prospect is None or not prospect.email:
            logger.warning("reply send skipped: no prospect email reply=%s", reply.id)
            return False

        if prospect.status in {"unsubscribed", "bounced", "dead"} or self._store.address_suppressed(
            reply.engagement_id, prospect.email
        ):
            return False
        origin = self._store.reply_origin(reply.id) or {}
        mailboxes = [mb for mb in self._store.list_mailboxes(tenant_id, status="active")
                     if getattr(mb, "provider", "gmail") == "gmail"]
        if origin.get("mailbox_id"):
            mailboxes = [mb for mb in mailboxes if mb.id == origin["mailbox_id"]]
        # Do not send an older inbound reply from an arbitrary mailbox.
        if len(mailboxes) != 1 or (reply.external_message_id and not origin):
            return False
        mailbox = mailboxes[0]
        thread_id = origin.get("thread_id")
        reference = (origin.get("rfc_message_id") or "").strip()
        if thread_id and (not origin.get("subject") or not re.fullmatch(r"<[^<>\s]+@[^<>\s]+>", reference)):
            return False
        dry_run = os.getenv("AUTOREACH_GMAIL_DRY_RUN", "").strip().lower() in ("1", "true", "yes", "on")

        adapter = RealGmailSendAdapter(
            sender_email=mailbox.email_address,
            token_store=DbTokenStore(store=self._store, mailbox_id=mailbox.id),
            dry_run=dry_run,
        )
        subject = origin.get("subject") or self._reply_subject(reply)
        job = Job(
            id=job_id,
            engagement_id=reply.engagement_id,
            agent_id="inbox_reply",
            kind=JobKind.EMAIL_REPLY_SEND,
            payload={
                "to_email": prospect.email,
                "subject": subject,
                "body_text": body,
                "thread_id": thread_id,
                "mailbox_id": mailbox.id,
                "in_reply_to": reference or None,
                "prospect_id": reply.prospect_id,
                "reply_id": reply.id,
            },
            prospect_id=reply.prospect_id,
            state=JobState.RUNNING.value,
        )
        if existing:
            job.updated_at = existing.updated_at
            job.created_at = existing.created_at
            if not self._store.update_job_if_current(job, previous=JobState.FAILED.value):
                return False
        elif not self._store.create_job_once(job):
            return False
        latest = self._store.get_reply(reply.id)
        if not latest or latest.status not in {"pending", "approved"}:
            job.state = JobState.FAILED.value
            job.last_error = "Reply is no longer pending."
            self._store.update_job_if_current(job, previous=JobState.RUNNING.value)
            return False
        context = DefaultAdapterContext(self._store, self._events, self._ledger)
        try:
            result = adapter.execute(job, context=context)
        except Exception:
            logger.exception("reply send failed reply=%s", reply.id)
            self._store.mark_delivery_unknown(job)
            return False
        job.result = dict(result.output or {})
        sent = result.succeeded and job.result.get("sent") is True and not job.result.get("dry_run")
        if job.result.get("delivery_unknown"):
            self._store.mark_delivery_unknown(job)
            return False
        if not sent:
            job.state = JobState.FAILED.value
            job.last_error = "preview_only" if job.result.get("dry_run") else (result.error or "send_failed")[:500]
            self._store.update_job_if_current(job, previous=JobState.RUNNING.value)
            return False
        job.state = JobState.SUCCEEDED.value
        # The operation that transitions the reply to sent emits the one reply.sent event.
        return self._store.update_job_if_current(job, previous=JobState.RUNNING.value)

    @staticmethod
    def _reply_subject(reply: Reply) -> str:
        snippet = (reply.snippet or "").strip()
        if snippet.lower().startswith("re:"):
            return snippet.split("\n", 1)[0][:120]
        return "Re: your note"


def build_reply_send_fn(*, store, events, ledger, tenant_id: str) -> Callable[[Reply, str], bool]:
    sender = ReplySender(store=store, events=events, ledger=ledger)

    def _send(reply: Reply, body: str) -> bool:
        return sender.send(reply, body, tenant_id=tenant_id)

    return _send
