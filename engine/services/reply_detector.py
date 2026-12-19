"""Gmail reply intake for known campaign threads.

Fetch headers first, then read an unseen inbound message when its body is
absent. Bind outcomes to their originating mailbox. Local suppression and
automated responses run even when AI is disabled. A model may draft for
review, but receipt of a message is never permission to send.
"""

from __future__ import annotations

import hashlib
import logging
from email.utils import parseaddr
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Callable, Iterable, Optional

from engine.adapters.db_token_store import DbTokenStore

from engine.adapters.gmail_token_store import (
    GmailTokenStore,
    TokenInvalid,
    TokenUnavailable,
)
from engine.core.protocols import CostLedger, EventSink, Store
from engine.core.types import (
    Event,
    EventKind,
)
from engine.llm.classifier import classify_and_draft
from engine.llm.gemini import GeminiClient
from engine.llm.metering import metered_draft
from engine.services.bounce_detector import extract_failed_recipient
from engine.services.inbound import address, delivery_status, header as _header, local_classification, visible_reply
from engine.services.operations import OperationsService
from engine.services.reply_actions import ReplyActionExecutor
from engine.signals.feature_flags import is_reply_ai_enabled

logger = logging.getLogger(__name__)


@dataclass
class ReplyDetectionResult:
    """Outcome of one detector pass over an Engagement."""

    prospects_scanned: int = 0
    threads_polled: int = 0
    threads_read: int = 0
    replies_recorded: int = 0
    auto_responders: int = 0
    duplicates_skipped: int = 0
    errors: list[str] = field(default_factory=list)
    fell_back_to_default: int = 0
    llm_cost_cents: int = 0
    token_invalid: bool = False
    bounces_detected: int = 0
    orphaned: int = 0
    local_decisions: int = 0


def _proposed_calendar_slots(store, engagement_id: str) -> str:
    """Best-effort freebusy summary for meeting-intent AI drafts."""
    try:
        resolver = getattr(store, "get_engagement_tenant_id", None)
        tenant_id = resolver(engagement_id) if callable(resolver) else None
        if not tenant_id:
            return ""
        from engine.services.google_calendar import (
            GoogleCalendarService,
            format_slots_for_reply,
        )
        slots = GoogleCalendarService(store=store, tenant_id=tenant_id).list_free_slots(
            days=7, slot_minutes=30, max_slots=3
        )
        return format_slots_for_reply(slots)
    except Exception:
        return ""


def read_thread_metadata(gmail, thread_id: str):
    """Read one known provider thread, without searching or downloading the inbox."""
    return gmail.users().threads().get(
        userId="me", id=thread_id, format="metadata",
        metadataHeaders=["From", "To", "Subject", "Message-ID", "In-Reply-To", "References",
                         "Date", "Auto-Submitted", "Content-Type"],
    ).execute()


class GmailReplyDetector:
    """
    Polls Gmail for replies to outbound messages.

    Constructed with the same dependencies as the rest of the engine: a Store
    (read prospects + their sent-event history), an EventSink (emit observability),
    a CostLedger (debit LLM costs), an OperationsService (land replies via the
    same code path as the manual cockpit form), and a GmailTokenStore + sender
    email (so it can authenticate as the same mailbox the sends went out from).

    For tests, `gmail_build` lets you swap in a fake gmail client.
    """

    def __init__(
        self,
        *,
        store: Store,
        events: EventSink,
        ledger: CostLedger,
        ops: OperationsService,
        token_store: GmailTokenStore,
        sender_email: str,
        gemini: Optional[GeminiClient] = None,
        gmail_build: Optional[Callable] = None,  # for tests
        mailbox_id: Optional[str] = None,
        monitor_version: Optional[str] = None,
    ) -> None:
        self._store = store
        self._events = events
        self._ledger = ledger
        self._ops = ops
        self._tokens = token_store
        self._sender = sender_email.lower().strip()
        self._gemini = gemini
        self._gmail_build = gmail_build
        self._mailbox_id = mailbox_id
        self._monitor_version = monitor_version

    # ─── Public API ─────────────────────────────────────────────────────

    def poll(self, engagement_id: str, *, max_prospects: int = 200) -> ReplyDetectionResult:
        """
        Scan one Engagement for new replies. Returns a summary report.

        Tolerates token issues (returns with `token_invalid=True`) so that
        callers in a cron loop don't crash the whole process for one bad
        engagement.
        """
        result = ReplyDetectionResult()

        engagement = self._store.get_engagement(engagement_id)
        if engagement is None:
            result.errors.append(f"engagement not found: {engagement_id}")
            return result

        # Authenticate. Token failures are surfaced but never raised.
        try:
            creds = self._tokens.load()
        except TokenUnavailable as exc:
            result.errors.append(f"token unavailable: {exc}")
            return result
        except TokenInvalid as exc:
            result.token_invalid = True
            if self._monitor_version:
                result.errors.append("Reconnect the sending account.")
                return result
            self._events.emit(
                Event(
                    id=_new_id("ev"),
                    kind=EventKind.GMAIL_TOKEN_INVALID,
                    engagement_id=engagement_id,
                    payload={"reason": str(exc), "scope": "reply_detector"},
                )
            )
            result.errors.append(f"token invalid: {exc}")
            return result

        gmail = self._build_gmail(creds)

        # Scan candidate prospects: those we've contacted and aren't terminal.
        candidates = list(
            self._iter_candidate_prospects(engagement_id, limit=max_prospects)
        )
        result.prospects_scanned = len(candidates)

        for prospect, thread_id in candidates:
            try:
                if self._monitor_version and not self._still_monitoring(engagement_id):
                    result.errors.append("Reply monitoring stopped.")
                    break
                self._poll_one_thread(
                    engagement_id=engagement_id,
                    prospect=prospect,
                    thread_id=thread_id,
                    booking_url=engagement.booking_url or "",
                    gmail=gmail,
                    result=result,
                )
            except Exception as exc:
                # Per-prospect resilience.
                if self._monitor_version:
                    result.errors.append("Thread could not be checked.")
                    continue
                logger.exception("reply detector failed on prospect %s", prospect.id)
                result.errors.append(f"{prospect.email}: {exc}")
                continue

        return result

    # ─── Internals ──────────────────────────────────────────────────────

    def _build_gmail(self, creds):
        if self._gmail_build is not None:
            return self._gmail_build(creds)
        from googleapiclient.discovery import build  # type: ignore

        return build("gmail", "v1", credentials=creds, cache_discovery=False)

    def _still_monitoring(self, engagement_id):
        from engine.storage.reply_monitor import generation
        active = self._store.get_engagement(engagement_id)
        return (active and active.status == "active"
                and generation(self._store, self._mailbox_id) == self._monitor_version)

    def _iter_candidate_prospects(self, engagement_id: str, *, limit: int):
        if limit < 1:
            return
        key = f"reply_cursor:{engagement_id}:{self._mailbox_id or 'local'}"
        if self._monitor_version:
            key += ":scheduled"
        def page(cursor):
            return self._store.pollable_threads(engagement_id, self._mailbox_id, after=cursor, limit=limit + 1,
                                                monitored=bool(self._monitor_version))
        after = self._store.get_kv(key) or ""
        rows = page(after)
        if not rows and after:
            rows = page("")
        if after or len(rows) > limit:
            self._store.set_kv(key, rows[limit - 1][1] if len(rows) > limit else "")
        yield from rows[:limit]

    def _record_bounce(self, *, engagement_id, prospect, snippet, result) -> None:
        """Emit EMAIL_BOUNCED for the sending mailbox so health routing reacts."""
        failed_recipient = extract_failed_recipient(snippet, getattr(prospect, "email", "") or "")
        self._events.emit(
            Event(
                id=_new_id("ev_bounce"),
                kind=EventKind.EMAIL_BOUNCED,
                engagement_id=engagement_id,
                prospect_id=getattr(prospect, "id", None),
                payload={
                    # Key to the sending mailbox both ways so check_health matches
                    # regardless of whether older events used id or email.
                    "mailbox_id": self._mailbox_id,
                    "mailbox_email": self._sender,
                    "sender_email": self._sender,
                    "failed_recipient": failed_recipient or getattr(prospect, "email", None),
                    "source": "gmail.dsn",
                },
            )
        )
        result.bounces_detected += 1

    def _poll_one_thread(
        self,
        *,
        engagement_id: str,
        prospect,
        thread_id: str,
        booking_url: str,
        gmail,
        result: ReplyDetectionResult,
    ) -> None:
        result.threads_polled += 1

        if self._monitor_version:
            from engine.storage.reply_monitor import accepted_messages
            accepted = accepted_messages(self._store, engagement_id, prospect.id, self._mailbox_id, thread_id)
            if not accepted:
                result.errors.append("Missing original message receipt.")
                return
        try:
            thread = read_thread_metadata(gmail, thread_id)
        except Exception as exc:
            err = repr(exc)
            if not self._monitor_version and any(s in err for s in ("404", "Not Found")):
                # Thread deleted on the user's side — skip silently.
                return
            raise

        messages = thread.get("messages", []) if isinstance(thread, dict) else []
        if self._monitor_version:
            if not self._still_monitoring(engagement_id):
                raise ValueError("Reply monitoring stopped.")
            if thread.get("id") != thread_id:
                raise ValueError("Unexpected provider thread.")
            start = next((i for i, msg in enumerate(messages) if msg.get("id") in accepted
                          and address(_header(msg, "From")) == self._sender
                          and address(_header(msg, "To")) == (prospect.email or "").casefold()), None)
            if start is None:
                raise ValueError("Original message unavailable.")
            messages = messages[start:]
        if not messages:
            return
        result.threads_read += 1

        # Find the original outbound message (first one from us) to ground
        # the LLM prompt. Falls back to empty strings if we can't find it.
        original_subject = ""
        original_body = ""
        for m in messages:
            from_header = _header(m, "From").lower()
            if self._sender and address(from_header) == self._sender:
                original_subject = _header(m, "Subject")
                original_body = m.get("snippet", "")
                break

        # Iterate inbound messages (not from us).
        for m in messages:
            msg_id = m.get("id")
            if not msg_id:
                continue

            from_header = _header(m, "From").lower()
            if self._sender and address(from_header) == self._sender:
                # Our own message; skip.
                continue
            if self._monitor_version:
                if "DRAFT" in (m.get("labelIds") or []):
                    continue
                if not self._still_monitoring(engagement_id):
                    raise ValueError("Reply monitoring stopped.")
                if (address(from_header) != (prospect.email or "").casefold()
                        and "multipart/report" not in _header(m, "Content-Type").lower()):
                    result.errors.append("Review an unmatched sender in Gmail.")
                    continue

            # A mailbox-local provider ID is also the replay key for bounces and auto-replies.
            origin = self._mailbox_id or f"{engagement_id}:{self._sender}"
            receipt = hashlib.sha256(f"{origin}:{msg_id}".encode()).hexdigest()
            if not self._store.claim_receipt(
                receipt, engagement_id=engagement_id, mailbox_id=self._mailbox_id, thread_id=thread_id,
                rfc_message_id=_header(m, "Message-ID"), subject=_header(m, "Subject") or original_subject,
            ):
                result.duplicates_skipped += 1
                continue
            # The successful claim already deduplicated this mailbox. Only consider
            # unlinked historical rows for the same person during an upgrade.
            existing = self._store.get_reply_by_external_id(
                msg_id, engagement_id=engagement_id, unlinked_prospect_id=prospect.id,
            )
            if existing and address(from_header) == (prospect.email or "").casefold():
                self._store.finish_receipt(receipt, "reply", existing.id)
                result.duplicates_skipped += 1
                continue

            # The Gmail metadata format does not guarantee a snippet. Only read
            # the unseen inbound message, never download its attachments.
            content_type = _header(m, "Content-Type").lower()
            if not m.get("snippet") or "multipart/report" in content_type:
                m = gmail.users().messages().get(userId="me", id=msg_id, format="full").execute()
                if not isinstance(m, dict) or m.get("id") != msg_id:
                    raise ValueError("Inbound message could not be read. Retry the sync.")
                if self._monitor_version and (m.get("threadId") != thread_id or
                        address(_header(m, "From")) != address(from_header) or not self._still_monitoring(engagement_id)):
                    raise ValueError("Inbound message no longer matches the authorized thread.")
            snippet = visible_reply(m)
            delivery = delivery_status(m, prospect.email or "")
            if delivery:
                if delivery == "failed":
                    self._record_bounce(engagement_id=engagement_id, prospect=prospect,
                                        snippet=prospect.email or "", result=result)
                    # A failed delivery is not a prospect reply and must not
                    # trigger an automatic follow-up.
                    current = self._store.get_prospect(prospect.id)
                    if current and current.status in {"new", "contacted", "sent"}:
                        self._store.save_prospect(replace(current, status="bounced",
                                                          research={**(current.research or {}), "bounced": True}))
                elif delivery in {"delayed", "transient_failure"}:
                    self._defer_prospect(prospect.id)
                else:
                    self._store.hold_delivery_report(receipt, engagement_id, prospect.id)
                    result.errors.append("Unmatched delivery report. Review the sending mailbox.")
                    result.local_decisions += 1
                    continue
                self._store.finish_receipt(receipt, delivery)
                result.local_decisions += 1
                continue

            if not address(from_header) or address(from_header) != (prospect.email or "").casefold():
                sender_name, sender_address = parseaddr(_header(m, "From"))
                self._store.save_orphaned_reply(
                    id="orphan_" + receipt, tenant_id=self._store.get_engagement_tenant_id(engagement_id),
                    from_email=sender_address, from_name=sender_name, subject=_header(m, "Subject"),
                    snippet=snippet, external_message_id=msg_id,
                )
                self._store.finish_receipt(receipt, "unmatched")
                result.orphaned += 1
                continue

            enabled = is_reply_ai_enabled() and bool(self._gemini) and getattr(self._gemini, "has_api_key", True)
            classification = local_classification(m, snippet, allow_model=enabled)
            if classification is None:
                classification = metered_draft(
                    lambda: classify_and_draft(
                        snippet=snippet, original_subject=original_subject, original_body=original_body,
                        booking_url=booking_url, proposed_slots=_proposed_calendar_slots(self._store, engagement_id),
                        client=self._gemini,
                    ),
                    ledger=self._ledger, engagement_id=engagement_id, purpose="reply_classify_and_draft",
                    key="cost_inbound_" + receipt,
                )
                if classification is None:
                    classification = local_classification(m, snippet, allow_model=False)
                    result.local_decisions += 1
            else:
                result.local_decisions += 1
            if classification.fallback_used:
                result.fell_back_to_default += 1
            result.llm_cost_cents += classification.estimated_cost_cents

            # Auto-responder handling: don't record as a real reply, just delay.
            if classification.classification == "auto":
                result.auto_responders += 1
                self._defer_prospect(prospect.id)
                self._store.finish_receipt(receipt, "auto")
                self._events.emit(
                    Event(
                        id=_new_id("ev"),
                        kind=EventKind.EMAIL_REPLY_RECEIVED,
                        engagement_id=engagement_id,
                        prospect_id=prospect.id,
                        payload={
                            "via": "gmail",
                            "auto_responder": True,
                            "external_message_id": msg_id,
                            "openinference_trace_id": classification.openinference_trace_id,
                        },
                    )
                )
                continue

            # Real reply — land it in the cockpit triage queue.
            reply = self._ops.record_reply(
                engagement_id=engagement_id,
                prospect_id=prospect.id,
                snippet=snippet,
                classification=classification.classification,
                suggested_reply=classification.suggested_reply,
                external_message_id=msg_id, receipt_id=receipt,
            )
            self._events.emit(
                Event(
                    id=_new_id("ev"),
                    kind=EventKind.REPLY_CLASSIFIED,
                    engagement_id=engagement_id,
                    prospect_id=prospect.id,
                    payload={
                        "classification": classification.classification,
                        "fallback_used": classification.fallback_used,
                        "external_message_id": msg_id,
                        "openinference_trace_id": classification.openinference_trace_id,
                    },
                )
            )
            self._run_reply_action(engagement_id, reply)
            result.replies_recorded += 1

    def _run_reply_action(self, engagement_id: str, reply) -> None:
        """The hosted pilot never delegates a send decision to the classifier."""
        ReplyActionExecutor(store=self._store, events=self._events).handle(reply, mode="hitl")

    def _defer_prospect(self, prospect_id: str) -> None:
        """Push next_send_after out 5 days for an auto-responder."""
        from datetime import timedelta
        from engine.core.types import Prospect

        prospect = self._store.get_prospect(prospect_id)
        if prospect is None:
            return
        # Prospect is frozen; replace.
        deferred_until = datetime.now(timezone.utc) + timedelta(days=5)
        new_raw = dict(prospect.raw)
        new_raw["next_send_after"] = deferred_until.isoformat()
        replacement = Prospect(
            id=prospect.id,
            engagement_id=prospect.engagement_id,
            email=prospect.email,
            full_name=prospect.full_name,
            company=prospect.company,
            title=prospect.title,
            raw=new_raw,
            research=prospect.research,
            status=prospect.status,
            created_at=prospect.created_at,
        )
        self._store.save_prospect(replacement)


class TenantMailboxReplyDetector:
    """Poll replies through the tenant's connected Gmail mailboxes."""

    def __init__(
        self,
        *,
        store: Store,
        events: EventSink,
        ledger: CostLedger,
        ops: OperationsService,
        gemini: Optional[GeminiClient] = None,
        gmail_build_factory: Optional[Callable[[object], Callable]] = None,
    ) -> None:
        self._store = store
        self._events = events
        self._ledger = ledger
        self._ops = ops
        self._gemini = gemini
        self._gmail_build_factory = gmail_build_factory

    def poll(self, engagement_id: str, *, max_prospects: int = 200,
             mailbox_id: Optional[str] = None, monitor_version: Optional[str] = None) -> ReplyDetectionResult:
        result = ReplyDetectionResult()
        tenant_id = self._tenant_id_for_engagement(engagement_id)
        if not tenant_id:
            result.errors.append(f"tenant not found for engagement: {engagement_id}")
            return result

        candidates = ([self._store.get_mailbox(mailbox_id)] if mailbox_id
                      else self._store.list_mailboxes(tenant_id))
        mailboxes = [
            mailbox for mailbox in candidates
            if mailbox is not None and mailbox.tenant_id == tenant_id
            and getattr(mailbox, "provider", "gmail") == "gmail"
            and getattr(mailbox, "status", "active") in {"active", "warming"}
        ]
        if not mailboxes:
            result.errors.append(f"no active gmail mailboxes for tenant: {tenant_id}")
            return result

        for mailbox in mailboxes:
            detector = GmailReplyDetector(
                store=self._store,
                events=self._events,
                ledger=self._ledger,
                ops=self._ops,
                # Background reads must keep a successful access refresh. The store uses
                # compare-and-swap so older work cannot replace renewed offline consent.
                token_store=DbTokenStore(store=self._store, mailbox_id=mailbox.id),
                sender_email=mailbox.email_address,
                gemini=self._gemini,
                gmail_build=self._gmail_build_for(mailbox),
                mailbox_id=mailbox.id,
                monitor_version=monitor_version,
            )
            mailbox_result = detector.poll(engagement_id, max_prospects=max_prospects)
            self._merge_result(result, mailbox_result)

        return result

    def _tenant_id_for_engagement(self, engagement_id: str) -> Optional[str]:
        resolver = getattr(self._store, "get_engagement_tenant_id", None)
        if callable(resolver):
            return resolver(engagement_id)
        return None

    def _gmail_build_for(self, mailbox: object) -> Optional[Callable]:
        if self._gmail_build_factory is None:
            return None
        return self._gmail_build_factory(mailbox)

    @staticmethod
    def _merge_result(target: ReplyDetectionResult, source: ReplyDetectionResult) -> None:
        target.prospects_scanned += source.prospects_scanned
        target.threads_polled += source.threads_polled
        target.threads_read += source.threads_read
        target.replies_recorded += source.replies_recorded
        target.auto_responders += source.auto_responders
        target.bounces_detected += source.bounces_detected
        target.orphaned += source.orphaned
        target.local_decisions += source.local_decisions
        target.duplicates_skipped += source.duplicates_skipped
        target.errors.extend(source.errors)
        target.fell_back_to_default += source.fell_back_to_default
        target.llm_cost_cents += source.llm_cost_cents
        target.token_invalid = target.token_invalid or source.token_invalid


# ─── Helpers ────────────────────────────────────────────────────────────────


def _new_id(prefix: str) -> str:
    import secrets

    return f"{prefix}_{secrets.token_hex(6)}"
