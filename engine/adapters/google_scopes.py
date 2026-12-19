"""Shared Google OAuth scopes for Gmail + Calendar (Attainly / AutoReach).

Mailbox connect and Calendar connect both request these scopes so a single
Google account refresh token can send mail and create Calendar events.
Existing mailboxes that connected before Calendar scopes were added need a
re-consent via POST /api/calendar/connect/start.
"""

from __future__ import annotations

import json
import os

GMAIL_SEND = "https://www.googleapis.com/auth/gmail.send"
GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
CALENDAR_EVENTS = "https://www.googleapis.com/auth/calendar.events"
CALENDAR_FREEBUSY = "https://www.googleapis.com/auth/calendar.freebusy"
OPENID = "openid"
USERINFO_EMAIL = "https://www.googleapis.com/auth/userinfo.email"
USERINFO_PROFILE = "https://www.googleapis.com/auth/userinfo.profile"

# Full consent set for mailbox + native Calendar booking.
# Include userinfo.profile: Google OIDC adds it whenever openid/email is
# requested, and oauthlib otherwise treats that as a fatal scope change.
GOOGLE_MAILBOX_SCOPES: list[str] = [
    GMAIL_SEND,
    GMAIL_READONLY,
    CALENDAR_EVENTS,
    CALENDAR_FREEBUSY,
    OPENID,
    USERINFO_EMAIL,
    USERINFO_PROFILE,
]


def google_api_disabled(exc: Exception) -> bool:
    """Recognize Google's two structured service-configuration errors only."""
    if getattr(getattr(exc, "resp", None), "status", None) != 403:
        return False
    try:
        payload = json.loads(getattr(exc, "content", b""))
    except (ValueError, TypeError):
        return False
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return False
    for key in ("errors", "details"):
        entries = error.get(key)
        if isinstance(entries, list) and any(
            isinstance(item, dict) and item.get("reason") in ("accessNotConfigured", "SERVICE_DISABLED")
            for item in entries
        ):
            return True
    return False


def relax_oauthlib_token_scope() -> None:
    """Allow Google to return a superset of requested scopes on token exchange.

    google-auth-oauthlib/oauthlib raises ``Warning: Scope has changed`` (an
    unhandled 500) when Google adds OIDC profile or previously granted scopes
    via ``include_granted_scopes``. Calendar connect already needed this;
    mailbox connect must match.
    """
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

# Google documents different grants for freeBusy.query and events.insert.
# Accept a broader permission if it was already granted, never request one.
CALENDAR_REQUIRED_SCOPES = frozenset({CALENDAR_EVENTS, CALENDAR_FREEBUSY})
_CALENDAR = "https://www.googleapis.com/auth/calendar"
_CALENDAR_WRITE = {_CALENDAR, CALENDAR_EVENTS, f"{_CALENDAR}.events.owned"}
_CALENDAR_AVAILABILITY = {
    _CALENDAR, CALENDAR_FREEBUSY, f"{_CALENDAR}.readonly", f"{_CALENDAR}.events.freebusy",
}


def normalize_scopes(scopes: list[str] | tuple[str, ...] | str | None) -> list[str]:
    if not scopes:
        return []
    if isinstance(scopes, str):
        scopes = scopes.split()
    out: list[str] = []
    seen: set[str] = set()
    for s in scopes:
        s = (s or "").strip()
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out


def has_calendar_scopes(scopes: list[str] | tuple[str, ...] | str | None) -> bool:
    return not missing_calendar_scopes(scopes)


def has_campaign_scopes(scopes: list[str] | tuple[str, ...] | str | None) -> bool:
    """Sending a campaign and stopping it on a reply need both Gmail capabilities."""
    granted = set(normalize_scopes(scopes))
    if granted.intersection({"https://mail.google.com/", "https://www.googleapis.com/auth/gmail.modify"}):
        return True
    return GMAIL_READONLY in granted and bool(
        granted.intersection({GMAIL_SEND, "https://www.googleapis.com/auth/gmail.compose"})
    )


def missing_calendar_scopes(scopes: list[str] | tuple[str, ...] | str | None) -> list[str]:
    granted = set(normalize_scopes(scopes))
    missing = []
    if not granted.intersection(_CALENDAR_WRITE):
        missing.append(CALENDAR_EVENTS)
    if not granted.intersection(_CALENDAR_AVAILABILITY):
        missing.append(CALENDAR_FREEBUSY)
    return missing
