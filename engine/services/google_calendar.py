"""Google Calendar free/busy + event booking for Attainly Unibox.

Uses the same mailbox OAuth credentials as Gmail (DbTokenStore).
Creates events on the primary calendar with optional Google Meet and
sendUpdates=all to request a Calendar invitation.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from engine.adapters.db_token_store import DbTokenStore
from engine.adapters.gmail_token_store import gmail_credentials_are_sendable
from engine.adapters.google_scopes import google_api_disabled, has_calendar_scopes, normalize_scopes
from engine.auth.mailbox_models import Mailbox


class CalendarNotConnected(RuntimeError):
    """No mailbox with Calendar scopes for this tenant."""


class CalendarApiError(RuntimeError):
    """Google Calendar API call failed."""


class CalendarApiDisabled(CalendarApiError):
    """The Google project does not have the Calendar API enabled."""


class CalendarOutcomeUnknown(CalendarApiError):
    """An insert may already have succeeded. Reconcile it before retrying."""


class CalendarSlotUnavailable(RuntimeError):
    """A requested time conflicts with an existing Calendar event."""


class CalendarInputError(ValueError):
    """The caller supplied an invalid time, timezone or attendee."""


@dataclass(frozen=True)
class FreeSlot:
    start: datetime
    end: datetime
    timezone: str

    def to_dict(self) -> dict[str, str]:
        return {
            "start_iso": self.start.isoformat(),
            "end_iso": self.end.isoformat(),
            "timezone": self.timezone,
        }


@dataclass(frozen=True)
class BookedEvent:
    event_id: str
    html_link: str
    meet_link: str
    start_iso: str
    end_iso: str
    hangout_link: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "event_id": self.event_id,
            "html_link": self.html_link,
            "meet_link": self.meet_link or self.hangout_link,
            "hangout_link": self.hangout_link,
            "start_iso": self.start_iso,
            "end_iso": self.end_iso,
        }


def mailbox_scopes(mailbox: Mailbox) -> list[str]:
    info = dict(mailbox.credentials_json or {})
    return normalize_scopes(info.get("scopes"))


def _calendar_ready(mailbox: Mailbox) -> bool:
    """Check locally available capabilities without claiming provider acceptance."""
    return (
        mailbox.provider == "gmail" and mailbox.status == "active"
        and has_calendar_scopes(mailbox_scopes(mailbox))
        and gmail_credentials_are_sendable(mailbox.credentials_json)[0]
    )


def find_calendar_mailbox(store, tenant_id: str) -> Optional[Mailbox]:
    """Return the first active Gmail mailbox with both Calendar permissions."""
    for m in store.list_mailboxes(tenant_id):
        if _calendar_ready(m):
            return m
    return None


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise CalendarInputError("Use a valid IANA timezone such as Europe/London.") from exc


def parse_calendar_time(value: str | datetime, *, default_tz: str | None = None) -> datetime:
    """Reject ambiguous or skipped local times rather than silently changing a booking."""
    try:
        if isinstance(value, datetime):
            dt = value
        else:
            raw = value.strip()
            if not re.match(r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}", raw):
                raise ValueError
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            if default_tz is None:
                raise ValueError
            zone = _zone(default_tz)
            dt = dt.replace(tzinfo=zone)
            if dt.utcoffset() != dt.replace(fold=1).utcoffset():
                raise CalendarInputError("Use an explicit UTC offset for times near a clock change.")
        return dt.astimezone(timezone.utc)
    except CalendarInputError:
        raise
    except (AttributeError, TypeError, ValueError, OverflowError) as exc:
        raise CalendarInputError("Use an ISO date and time with a UTC offset.") from exc


def _build_calendar_service(creds):
    from googleapiclient.discovery import build  # type: ignore

    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def _busy_ranges(service, start: datetime, end: datetime, timezone_name: str):
    body = {
        "timeMin": start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "timeMax": end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "timeZone": timezone_name,
        "items": [{"id": "primary"}],
    }
    try:
        fb = service.freebusy().query(body=body).execute()
        primary = fb["calendars"]["primary"]
        if fb.get("error") or primary.get("errors") or not isinstance(primary.get("busy"), list):
            raise ValueError
        ranges = []
        for block in primary["busy"]:
            left = parse_calendar_time(block["start"])
            right = parse_calendar_time(block["end"])
            if right <= left:
                raise ValueError
            ranges.append((left, right))
        return ranges
    except Exception as exc:
        if google_api_disabled(exc):
            raise CalendarApiDisabled(
                "Ask your administrator to enable the Google Calendar API in the Google Cloud project "
                "used for Gmail. Then check available times again."
            ) from exc
        raise CalendarApiError("Calendar availability could not be verified. Try again.") from exc


def verify_calendar_availability(creds) -> None:
    """Probe one minute on the primary calendar. Discard busy times and never list events."""
    start = datetime.now(timezone.utc).replace(microsecond=0)
    _busy_ranges(_build_calendar_service(creds), start, start + timedelta(minutes=1), "UTC")


class GoogleCalendarService:
    """Free/busy lookup + event creation against a tenant mailbox."""

    def __init__(self, *, store, tenant_id: str, mailbox_id: str | None = None) -> None:
        self._store = store
        self._tenant_id = tenant_id
        self._mailbox_id = mailbox_id

    def resolve_mailbox(self) -> Mailbox:
        if self._mailbox_id:
            m = self._store.get_mailbox(self._mailbox_id)
            if m is None or m.tenant_id != self._tenant_id:
                raise CalendarNotConnected("mailbox not found for tenant")
            if not _calendar_ready(m):
                raise CalendarNotConnected("Reconnect an active Gmail mailbox with Calendar permissions.")
            return m
        m = find_calendar_mailbox(self._store, self._tenant_id)
        if m is None:
            raise CalendarNotConnected(
                "Google Calendar not connected — complete Calendar OAuth first"
            )
        return m

    def _credentials(self, mailbox: Mailbox):
        return DbTokenStore(store=self._store, mailbox_id=mailbox.id).load()

    def _service(self, mailbox: Mailbox):
        try:
            return _build_calendar_service(self._credentials(mailbox))
        except Exception as exc:
            raise CalendarNotConnected("Google Calendar not connected. Reconnect this mailbox.") from exc

    def status(self) -> dict[str, Any]:
        mailboxes = [
            m
            for m in self._store.list_mailboxes(self._tenant_id)
            if m.status == "active" and m.provider == "gmail"
            and (not self._mailbox_id or m.id == self._mailbox_id)
        ]
        cal = next((m for m in mailboxes if _calendar_ready(m)), None)
        gmail = mailboxes[0] if mailboxes else None
        scopes = mailbox_scopes(cal) if cal else (mailbox_scopes(gmail) if gmail else [])
        return {
            "connected": cal is not None,
            "email": cal.email_address if cal else (gmail.email_address if gmail else None),
            "mailbox_id": cal.id if cal else (gmail.id if gmail else None),
            "scopes": scopes,
            "has_gmail": gmail is not None,
            "needs_reconsent": gmail is not None and cal is None,
            "calendar_id": "primary",
        }

    def list_free_slots(
        self,
        *,
        days: int = 7,
        slot_minutes: int = 30,
        max_slots: int = 8,
        timezone_name: str = "America/New_York",
        workday_start_hour: int = 9,
        workday_end_hour: int = 17,
        now: datetime | None = None,
    ) -> list[FreeSlot]:
        mailbox = self.resolve_mailbox()
        tz = _zone(timezone_name)

        now_utc = now or datetime.now(timezone.utc)
        local_now = now_utc.astimezone(tz)
        window_start = local_now.replace(minute=0, second=0, microsecond=0)
        if window_start < local_now:
            window_start += timedelta(hours=1)
        window_end = (local_now + timedelta(days=max(1, days))).replace(
            hour=workday_end_hour, minute=0, second=0, microsecond=0
        )

        busy_ranges = _busy_ranges(self._service(mailbox), window_start, window_end, timezone_name)

        slots: list[FreeSlot] = []
        cursor = window_start
        step = timedelta(minutes=max(15, slot_minutes))
        slot_len = timedelta(minutes=max(15, slot_minutes))

        while cursor + slot_len <= window_end and len(slots) < max_slots:
            local = cursor.astimezone(tz)
            end_local = (cursor + slot_len).astimezone(tz)
            in_workday = (
                local.weekday() < 5
                and local.date() == end_local.date()
                and local.hour >= workday_start_hour
                and end_local.hour <= workday_end_hour
                and not (end_local.hour == workday_end_hour and end_local.minute > 0)
            )
            if in_workday:
                slot_start = cursor.astimezone(timezone.utc)
                slot_end = (cursor + slot_len).astimezone(timezone.utc)
                if slot_start >= now_utc and not _overlaps_busy(slot_start, slot_end, busy_ranges):
                    slots.append(
                        FreeSlot(start=slot_start, end=slot_end, timezone=timezone_name)
                    )
            cursor += step
        return slots

    def book_event(
        self,
        *,
        prospect_email: str,
        start_iso: str | datetime,
        end_iso: str | datetime,
        prospect_name: str = "",
        title: str = "",
        description: str = "",
        timezone_name: str = "UTC",
        create_meet: bool = True,
        mailbox_check_id: str | None = None,
    ) -> BookedEvent:
        mailbox = self.resolve_mailbox()
        _zone(timezone_name)
        start = parse_calendar_time(start_iso, default_tz=timezone_name)
        end = parse_calendar_time(end_iso, default_tz=timezone_name)
        if end <= start:
            raise CalendarInputError("end_iso must be after start_iso")
        if start <= datetime.now(timezone.utc):
            raise CalendarInputError("Choose a future meeting time.")

        attendee_email = (prospect_email or "").strip().lower()
        if not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+", attendee_email):
            raise CalendarInputError("A valid prospect email is required.")

        service = self._service(mailbox)
        if _overlaps_busy(start, end, _busy_ranges(service, start, end, timezone_name)):
            raise CalendarSlotUnavailable("That Calendar slot is busy. Choose a different time.")
        # Google accepts lowercase base32hex IDs. A stable subset of that alphabet
        # lets the provider recognize the same invitation after a network retry.
        identity = "\n".join((self._tenant_id, mailbox.id, attendee_email, start.isoformat(), end.isoformat()))
        event_id = hashlib.sha256(identity.encode()).hexdigest()
        if mailbox_check_id:
            event_id = mailbox_check_event_id(mailbox_check_id)

        display = (prospect_name or "").strip() or attendee_email.split("@")[0]
        summary = (title or "").strip() or f"Attainly intro with {display}"
        desc = (description or "").strip() or (
            "Booked via Attainly Unibox. Looking forward to the conversation."
        )

        event: dict[str, Any] = {
            "id": event_id,
            "summary": summary,
            "description": desc,
            "start": {
                "dateTime": start.isoformat().replace("+00:00", "Z"),
                "timeZone": "UTC",
            },
            "end": {
                "dateTime": end.isoformat().replace("+00:00", "Z"),
                "timeZone": "UTC",
            },
            "attendees": [{"email": attendee_email, "displayName": display}],
            "reminders": {"useDefault": True},
        }
        if mailbox_check_id:
            event["extendedProperties"] = {"private": {"attainlyMailboxCheck": mailbox_check_id}}
            event["reminders"] = {"useDefault": False}
            event["guestsCanInviteOthers"] = False
            event["visibility"] = "private"
        if create_meet:
            event["conferenceData"] = {
                "createRequest": {
                    "requestId": f"attainly-{event_id}",
                    "conferenceSolutionKey": {"type": "hangoutsMeet"},
                }
            }

        try:
            created = (
                service.events()
                .insert(
                    calendarId="primary",
                    body=event,
                    conferenceDataVersion=1 if create_meet else 0,
                    sendUpdates="all",
                )
                .execute()
            )
        except Exception as exc:
            status = getattr(getattr(exc, "resp", None), "status", None)
            if status in (400, 401, 403, 404, 422, 429):
                raise CalendarApiError(f"Google Calendar rejected the invitation (HTTP {status}).") from exc
            raise CalendarOutcomeUnknown(
                f"Check Calendar event {event_id} before retrying. Its creation could not be confirmed."
            ) from exc
        if not isinstance(created, dict) or not created.get("id") or created.get("status") == "cancelled":
            raise CalendarOutcomeUnknown(
                f"Check Calendar event {event_id} before retrying. Its creation could not be confirmed."
            )

        meet_link = _extract_meet_link(created)
        return BookedEvent(
            event_id=str(created.get("id") or ""),
            html_link=str(created.get("htmlLink") or ""),
            meet_link=meet_link,
            hangout_link=str(created.get("hangoutLink") or ""),
            start_iso=start.isoformat(),
            end_iso=end.isoformat(),
        )


def mailbox_check_event_id(check_id: str) -> str:
    return hashlib.sha256(("attainly-mailbox-check:" + check_id).encode()).hexdigest()


def _overlaps_busy(
    start: datetime,
    end: datetime,
    busy: list[tuple[datetime, datetime]],
) -> bool:
    for b_start, b_end in busy:
        if start < b_end and end > b_start:
            return True
    return False


def _extract_meet_link(event: dict[str, Any]) -> str:
    hangout = str(event.get("hangoutLink") or "").strip()
    if hangout:
        return hangout
    conf = event.get("conferenceData") or {}
    for ep in conf.get("entryPoints") or []:
        if (ep.get("entryPointType") or "") == "video" and ep.get("uri"):
            return str(ep["uri"])
    return ""


def format_slots_for_reply(slots: list[FreeSlot], *, limit: int = 3) -> str:
    """Human-readable slot list for AI drafts / confirmations."""
    if not slots:
        return ""
    parts: list[str] = []
    for s in slots[:limit]:
        local = s.start
        try:
            local = s.start.astimezone(ZoneInfo(s.timezone))
        except Exception:
            pass
        label = local.strftime("%a %b %d at %I:%M %p %Z")
        # Drop leading zero on hour for readability (portable; %-I is POSIX-only).
        parts.append(label.replace(" at 0", " at "))
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return f"{parts[0]} or {parts[1]}"
    return ", ".join(parts[:-1]) + f", or {parts[-1]}"
