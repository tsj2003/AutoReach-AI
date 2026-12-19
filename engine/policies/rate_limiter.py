"""Daily send limits in UTC. Dispatch uses a short database reservation.

can_send is a read-only estimate. reserve evaluates the same policy while
holding the campaign, workspace and mailbox locks, before any provider I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from engine.core.protocols import EventSink, Store


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    reason: str
    retry_after_seconds: Optional[int] = None


DEFAULT_MAX_EMAILS_PER_DAY = 200
DEFAULT_WINDOW_START_HOUR = 0
DEFAULT_WINDOW_END_HOUR = 24


def evaluate_send_policy(metadata: dict, sent: int, now: datetime) -> RateLimitDecision:
    try:
        cap = int(metadata.get("max_emails_per_day", DEFAULT_MAX_EMAILS_PER_DAY))
        start = int(metadata.get("sending_window_start", DEFAULT_WINDOW_START_HOUR))
        end = int(metadata.get("sending_window_end", DEFAULT_WINDOW_END_HOUR))
    except (ValueError, TypeError):
        return RateLimitDecision(False, "Invalid campaign send limits.")
    if not (0 <= start < end <= 24) or cap < 0:
        return RateLimitDecision(False, "Invalid campaign send limits.")
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if sent >= cap:
        next_open = today + timedelta(days=1, hours=start)
        return RateLimitDecision(False, f"daily send cap reached ({sent}/{cap})",
                                 max(1, int((next_open - now).total_seconds())))
    if not start <= now.hour < end:
        next_open = today + timedelta(days=int(now.hour >= end), hours=start)
        return RateLimitDecision(False, f"outside sending window ({start}:00–{end}:00 UTC)",
                                 max(1, int((next_open - now).total_seconds())))
    return RateLimitDecision(True, "ok")


class SendRateLimiter:
    def __init__(self, *, store: Store, events: EventSink) -> None:
        self._store = store
        self._events = events

    def can_send(self, engagement_id: str) -> RateLimitDecision:
        eng = self._store.get_engagement(engagement_id)
        if eng is None or eng.status != "active":
            return RateLimitDecision(False, "engagement not found or inactive")
        now = datetime.now(timezone.utc)
        return evaluate_send_policy(eng.metadata or {}, self._store.delivery_count(engagement_id, now), now)

    def reserve(self, job_id: str, engagement_id: str, mailbox_id: Optional[str], *,
                outbound_to: Optional[str] = None, prospect_id: Optional[str] = None) -> RateLimitDecision:
        return self._store.reserve_delivery(
            job_id, engagement_id, mailbox_id, outbound_to=outbound_to, prospect_id=prospect_id,
        )
