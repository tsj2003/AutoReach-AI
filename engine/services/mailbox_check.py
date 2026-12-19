"""A fixed, manual round trip between two of the same owner's connected accounts.

Never search either inbox. Never authorize campaign jobs or auto-send a reply.
The only provider content eligible for AI is the literal example reply below.
"""
import os
import re
import secrets
from datetime import datetime, timezone

from engine.adapters.db_token_store import DbTokenStore
from engine.adapters.email_gmail_real import GmailMailer
from engine.adapters.gmail_token_store import gmail_credentials_are_sendable
from engine.adapters.google_scopes import google_api_disabled, has_calendar_scopes, has_campaign_scopes
from engine.core.types import EventKind, Job, JobKind
from engine.llm.classifier import classify_and_draft
from engine.llm.factory import build_llm_client
from engine.llm.metering import record_draft_cost
from engine.policies.rate_limiter import RateLimitDecision
from engine.services.google_calendar import CalendarApiDisabled, verify_calendar_availability
from engine.services.inbound import address, delivery_status, header, local_classification, visible_reply
from engine.services.mailbox_health import MailboxHealthMonitor
from engine.services.reply_detector import read_thread_metadata
from engine.signals.feature_flags import is_engine_paused, is_reply_ai_enabled
from engine.storage.mailbox_check import HELD, CheckStorage, pair_digest


EXAMPLE_REPLY = "Yes, I am interested. Please schedule a test meeting."
BODY = (
    "This is a one-time Attainly mailbox check between your own accounts.\n\n"
    "To test reply detection and request a temporary calendar invitation, reply with this line:\n\n"
    + EXAMPLE_REPLY + "\n\nNothing will be booked automatically. If you did not request this test, ignore it."
)


class CheckError(Exception):
    """A user-facing problem. Provider responses and mailbox content stay private."""


def subject(check_id):
    return "Attainly mailbox check " + check_id[-12:]


def _owned(box, user):
    return (box and box.tenant_id == user.tenant_id and box.user_id == user.user_id
            and box.provider == "gmail" and box.status in {"active", "paused"}
            and re.fullmatch(r"[^,\s@<>;:]+@[^,\s@<>;:]+\.[^,\s@<>;:]+", box.email_address)
            and box.credentials_json and box.oauth_client_id)


def _ready(box):
    return (box.status == "active" and has_campaign_scopes(box.credentials_json.get("scopes"))
            and gmail_credentials_are_sendable(box.credentials_json)[0])


def _live():
    return (not is_engine_paused()
            and os.getenv("AUTOREACH_RUNTIME_SMART_DISPATCH", "").strip().lower() in {"1", "true", "yes", "on"}
            and os.getenv("AUTOREACH_GMAIL_DRY_RUN", "").strip().lower() not in {"1", "true", "yes", "on"})


def _gmail(creds, sender):
    """Verify the identity at Google before making any write or reading a thread."""
    from googleapiclient.discovery import build
    client = build("gmail", "v1", credentials=creds, cache_discovery=False)
    profile = client.users().getProfile(userId="me", fields="emailAddress").execute()
    if (profile.get("emailAddress") or "").lower() != sender.email_address.lower():
        raise CheckError("Google returned a different account. Reconnect the sender.")
    return client


def _utc(stamp):
    return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


class _CheckContext:
    """Use GmailMailer with a diagnostic reservation and ledger, outside campaign reporting."""
    def __init__(self, service, pair, day):
        self.service = service
        self.sender, self.recipient = pair
        self.day = day
        self.reserved = False

    def reserve_delivery(self, job, mailbox_id):
        if (not _live() or mailbox_id != self.sender.id or job.engagement_id != self.service.db.scope
                or job.payload != {"to_email": self.recipient.email_address, "subject": subject(job.id),
                                   "body_text": BODY}):
            return RateLimitDecision(False, "Live mailbox checks are unavailable.")
        health = MailboxHealthMonitor(store=self.service.store, events=self.service.events)
        if not health.check_health(self.sender.id).healthy:
            return RateLimitDecision(False, "This sender needs a mailbox health review.")
        decision = self.service.db.reserve(job.id, self.day, self.sender, self.recipient)
        self.reserved = decision.allowed
        return decision

    def finish_delivery(self, job_id, *, outcome):
        # A retryable HTTP failure can occur after a write. Keep the slot until
        # the adapter reports whether this was a definite rejection.
        if outcome != "failed":
            self.service.store.finish_delivery(job_id, outcome=outcome)

    def emit(self, event):
        if event.kind == EventKind.EMAIL_SENT:
            message = event.payload["gmail_message_id"]
            thread = event.payload.get("gmail_thread_id")
            self.service.transition(event.job_id, "sending", "sent" if thread else "unknown",
                                    message_id=message, thread_id=thread)

    def debit(self, cost):
        self.service.ledger.debit(cost)


class MailboxCheck:
    def __init__(self, store, events, ledger, user):
        self.user = user
        self.store, self.events, self.ledger = store, events, ledger
        self.db = CheckStorage(store, user)

    def summary(self):
        boxes = [m for m in self.store.list_mailboxes(self.user.tenant_id) if _owned(m, self.user)]
        row = self.db.latest()
        day = datetime.now(timezone.utc).date().isoformat()
        check = None
        if row:
            check = {key: row[key] for key in ("id", "state", "day", "sender_id", "recipient_id",
                                              "triage", "classification", "draft_ready")}
            check.update(subject=subject(row["id"]), accepted=bool(row["message_id"]),
                         replied=bool(row["reply_id"]), updated_at=_utc(row["updated_at"]).isoformat(),
                         calendar_start=_utc(row["calendar_start"]).isoformat() if row["calendar_start"] else None)
        return dict(day=day, check=check, live=_live(), reply=EXAMPLE_REPLY, body=BODY,
                    can_start=not row or (row["day"] < day and row["state"] not in HELD),
                    senders=[m.id for m in boxes if _ready(m)], recipients=[m.id for m in boxes])

    def pair(self, sender_id, recipient_id, *, row=None):
        sender, recipient = (self.store.get_mailbox(mid) for mid in (sender_id, recipient_id))
        if (not _owned(sender, self.user) or not _owned(recipient, self.user) or not _ready(sender)
                or sender.email_address.casefold() == recipient.email_address.casefold()
                or (row and row["pair_digest"] != pair_digest(sender, recipient))):
            raise CheckError("Choose an active sender and another Gmail account you own in this workspace.")
        return sender, recipient

    def current(self, check_id, *allowed):
        row = self.db.latest()
        if not row or row["id"] != check_id or row["state"] not in allowed:
            raise CheckError("This check changed. Refresh to see the latest result.")
        return row, self.pair(row["sender_id"], row["recipient_id"], row=row)

    def transition(self, check_id, expected, state, **values):
        if not self.db.advance(check_id, expected, state, **values):
            raise CheckError("This check or its mailbox eligibility changed. Refresh before continuing.")

    def _tokens(self, sender):
        return DbTokenStore(store=self.store, mailbox_id=sender.id, read_only=True)

    def send(self, sender_id, recipient_id, day):
        if not _live():
            raise CheckError("Live sending is disabled. No test email was sent.")
        sender, recipient = self.pair(sender_id, recipient_id)
        planned = self.summary()
        if day != planned["day"] or not planned["can_start"]:
            raise CheckError("Refresh to see the existing check before starting another.")
        check_id = "mck_" + secrets.token_hex(16)
        job = Job(id=check_id, engagement_id=self.db.scope, agent_id="mailbox_check",
                  kind=JobKind.EMAIL_SEND, max_attempts=1,
                  payload={"to_email": recipient.email_address, "subject": subject(check_id), "body_text": BODY})
        context = _CheckContext(self, (sender, recipient), day)
        adapter = GmailMailer(sender_email=sender.email_address, token_store=self._tokens(sender),
                              gmail_build=lambda creds: _gmail(creds, sender))
        try:
            result = adapter.execute(job, context=context)
        except Exception as exc:
            raise CheckError("Could not confirm the result. Refresh and check Sent before taking action.") from exc
        if not context.reserved:
            if result.output.get("policy_blocked"):
                raise CheckError(result.error)
            raise CheckError("Gmail access could not be verified. No email was sent. Reconnect the sender.")
        if not (result.succeeded and result.output.get("sent") and not result.output.get("dry_run")):
            unknown = result.output.get("delivery_unknown") or result.retryable
            self.store.finish_delivery(check_id, outcome="unknown" if unknown else "failed")
            self.transition(check_id, "sending", "unknown" if unknown else "rejected")

    def gmail(self, sender):
        try:
            credentials = self._tokens(sender).load()
            return _gmail(credentials, sender), credentials
        except Exception as exc:
            raise CheckError("Gmail access could not be verified. Reconnect the sender.") from exc

    def access(self, sender_id):
        """Owner-initiated checks never change the connection or consume a send slot."""
        sender = self.store.get_mailbox(sender_id)
        if not _live() or not _owned(sender, self.user) or not _ready(sender):
            raise CheckError("Choose one of your active Gmail senders while live checks are enabled.")
        gmail, calendar = "unverified", "not_checked"
        try:
            _, creds = self.gmail(sender)
        except CheckError as exc:
            if google_api_disabled(exc.__cause__):
                gmail = "disabled"
        else:
            gmail = "verified"
            if not has_calendar_scopes(sender.credentials_json.get("scopes")):
                calendar = "permission_required"
            else:
                try:
                    verify_calendar_availability(creds)
                    calendar = "verified"
                except CalendarApiDisabled:
                    calendar = "disabled"
                except Exception:
                    calendar = "unverified"
        return dict(sender_id=sender.id, gmail=gmail, calendar=calendar,
                    checked_at=datetime.now(timezone.utc).isoformat())

    def read_reply(self, check_id):
        row, (sender, recipient) = self.current(check_id, "sent")
        gmail, _ = self.gmail(sender)
        try:
            message = _find_reply(gmail, row, sender.email_address.lower(), recipient.email_address.lower())
        except Exception as exc:
            raise CheckError("Could not verify the original Gmail thread. No other messages were checked.") from exc
        if not message:
            return "No matching reply yet. Reply in the original Gmail thread, then check again."
        text = visible_reply(message)
        local = local_classification(message, text, allow_model=False)
        # Only a typed, exact example can unlock the separate Calendar action.
        if (not example_only(text) or local.classification != "needs_review"
                or delivery_status(message, recipient.email_address)):
            self.transition(check_id, "sent", "review", reply_id=message["id"],
                            triage="local", classification=local.classification)
            return "A different response arrived. The invitation is locked."
        self.transition(check_id, "sent", "classifying", reply_id=message["id"])
        triage, result = "local", local
        if is_reply_ai_enabled():
            try:
                model = build_llm_client()
                if model.has_api_key and local_classification(message, EXAMPLE_REPLY, allow_model=True) is None:
                    result = classify_and_draft(snippet=EXAMPLE_REPLY, original_subject="Attainly mailbox check",
                                                original_body=BODY, client=model)
                    triage = "fallback" if result.fallback_used else "model"
                    if result.estimated_cost_cents:
                        record_draft_cost(result, ledger=self.ledger, engagement_id=self.db.scope,
                                          purpose="mailbox_check", job_id=check_id, cost_id="cost_ai_" + check_id)
            except Exception:
                triage, result = "fallback", local
        self.transition(check_id, "classifying", "replied", triage=triage,
                        classification=result.classification, draft_ready=bool(result.suggested_reply))
        return "Reply matched. No follow-up email was sent."


def example_only(text):
    """Gmail can wrap a quoted attribution onto two or more physical lines."""
    first, _, tail = text.partition("\n")
    if first != EXAMPLE_REPLY:
        return False
    return not tail or bool(re.fullmatch(r"On [^<>]{1,320}<[^\s<>]+@[^\s<>]+> wrote:", " ".join(tail.split())))


def _find_reply(gmail, row, sender, recipient):
    thread = read_thread_metadata(gmail, row["thread_id"])
    if thread.get("id") != row["thread_id"]:
        raise ValueError("Wrong Gmail thread")
    messages = thread.get("messages") or []
    original = next((m for m in messages if m.get("id") == row["message_id"]), None)
    if (not original or address(header(original, "From")) != sender or address(header(original, "To")) != recipient
            or header(original, "Subject") != subject(row["id"]) or not header(original, "Message-ID")):
        raise ValueError("Original message missing")
    reference = header(original, "Message-ID").strip()

    def matches(m):
        return (m.get("threadId") == row["thread_id"] and m.get("id") and m["id"] != row["message_id"]
                and not set(m.get("labelIds", ())).intersection({"DRAFT", "SENT", "TRASH", "SPAM"})
                and address(header(m, "From")) == recipient and address(header(m, "To")) == sender
                and header(m, "In-Reply-To").strip() == reference)

    candidate = next((m for m in reversed(messages) if matches(m)), None)
    if not candidate:
        return None
    full = gmail.users().messages().get(userId="me", id=candidate["id"], format="full").execute()
    if full.get("id") != candidate["id"] or not matches(full):
        raise ValueError("Message changed")
    return full
