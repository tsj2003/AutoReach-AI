"""
Default AgentContext and AdapterContext implementations.

These satisfy the Protocols in `engine.core.protocols` so AgentRunners and
Adapters can stay decoupled from the storage/event-sink concrete classes.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, Optional

from engine.core.protocols import CostLedger, EventSink, Store
from engine.core.types import (
    CostEntry,
    Engagement,
    Event,
    Job,
    JobKind,
    Prospect,
)


class DefaultAgentContext:
    """Read-only view passed to AgentRunner.plan()."""

    def __init__(self, store: Store, events: EventSink) -> None:
        self._store = store
        self._events = events

    def get_engagement(self, engagement_id: str) -> Optional[Engagement]:
        return self._store.get_engagement(engagement_id)

    def list_prospects(
        self,
        engagement_id: str,
        *,
        status: Optional[str] = None,
        limit: int = 100,
        unplanned_only: bool = False,
    ) -> Iterable[Prospect]:
        return self._store.list_prospects(engagement_id, status=status, limit=limit, unplanned_only=unplanned_only)

    def sequence_progress(
        self, engagement_id: str, *, delays: list[int], now: datetime, limit: int,
    ) -> tuple[int, list[tuple[Prospect, int]]]:
        return self._store.sequence_progress(engagement_id, delays=delays, now=now, limit=limit)

    def list_recent_events(
        self,
        engagement_id: str,
        *,
        limit: int = 50,
    ) -> Iterable[Event]:
        return self._events.list_recent(engagement_id=engagement_id, limit=limit)


class DefaultAdapterContext:
    """Read+write view passed to Adapter.execute()."""

    def __init__(self, store: Store, events: EventSink, ledger: CostLedger) -> None:
        self._store = store
        self._events = events
        self._ledger = ledger

    def get_engagement(self, engagement_id: str) -> Optional[Engagement]:
        return self._store.get_engagement(engagement_id)

    def get_prospect(self, prospect_id: str) -> Optional[Prospect]:
        return self._store.get_prospect(prospect_id)

    def emit(self, event: Event) -> None:
        self._events.emit(event)

    def debit(self, cost: CostEntry) -> None:
        self._ledger.debit(cost)

    def reserve_delivery(self, job: Job, mailbox_id: Optional[str]):
        from engine.policies.rate_limiter import RateLimitDecision, SendRateLimiter
        from engine.services.mailbox_health import MailboxHealthMonitor

        from engine.signals.feature_flags import is_engine_paused
        if is_engine_paused():
            return RateLimitDecision(False, "Sending is paused.")
        if mailbox_id:
            health = MailboxHealthMonitor(store=self._store, events=self._events).check_health(mailbox_id)
            if not health.healthy:
                return RateLimitDecision(False, "Mailbox unavailable. " + health.reason)
        if job.prospect_id:
            contact = self._store.get_prospect(job.prospect_id)
            if (not contact or not contact.email or contact.status in {"unsubscribed", "dead", "bounced"}
                    or self._store.address_suppressed(job.engagement_id, contact.email)):
                return RateLimitDecision(False, "Recipient is no longer eligible.")
        return SendRateLimiter(store=self._store, events=self._events).reserve(
            job.id, job.engagement_id, mailbox_id,
            prospect_id=job.prospect_id,
            outbound_to=(job.payload.get("to_email") or "") if job.kind == JobKind.EMAIL_SEND else None,
        )

    def finish_delivery(self, job_id: str, *, outcome: str) -> None:
        self._store.finish_delivery(job_id, outcome=outcome)
