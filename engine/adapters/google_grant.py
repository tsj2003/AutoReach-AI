"""Track offline consent separately from the one-hour access token.

Only a fresh offline grant can start a new clock. An administrator can state the
audience of the platform's own client. Other clients and old grants are unknown.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone


def dedicated_id():
    return os.getenv("AUTOREACH_GOOGLE_MAIL_CLIENT_ID", "").strip()


def platform_client():
    """New Gmail and Calendar grants can move independently of sign-in and stored authorizations."""
    client_id = dedicated_id()
    secret = os.getenv("AUTOREACH_GOOGLE_MAIL_CLIENT_SECRET", "").strip()
    if client_id or secret:
        return client_id, secret
    return os.getenv("GOOGLE_CLIENT_ID", "").strip(), os.getenv("GOOGLE_CLIENT_SECRET", "").strip()


def _mode(client_id):
    for configured, name in (
        (dedicated_id(), "AUTOREACH_GOOGLE_MAIL_AUDIENCE"),
        (os.getenv("GOOGLE_CLIENT_ID", "").strip(), "AUTOREACH_GOOGLE_AUDIENCE"),
    ):
        if configured and client_id == configured:
            audience = os.getenv(name, "").strip().lower()
            if audience in {"testing", "production", "internal"}:
                return audience
            return "unknown"
    return "unknown"


def _utc(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (ValueError, OverflowError):
        return None


def record_consent(info, previous, response, *, now):
    """Call after the authorization-code exchange, never for access-token refresh."""
    if not info.get("refresh_token") or info["refresh_token"] == (previous or {}).get("refresh_token"):
        return
    mode = _mode(info.get("client_id"))
    due = now + timedelta(days=7) if mode == "testing" else None
    basis = "testing" if due else "unknown"
    # Google may explicitly return the lifetime of a time-limited refresh token.
    seconds = (response or {}).get("refresh_token_expires_in") if isinstance(response, dict) else None
    if type(seconds) is int or (isinstance(seconds, str) and seconds.isascii() and seconds.isdigit()
                                 and len(seconds) <= 10):
        if 0 <= int(seconds) <= 3_155_760_000:
            expiry = now + timedelta(seconds=int(seconds))
            if not due or expiry <= due:
                due, basis = expiry, "provider"
    info["offline_grant"] = dict(
        audience=mode, granted_at=now.isoformat(), review_by=due.isoformat() if due else None, basis=basis,
    )


def prior_grant(mailbox):
    if not mailbox or mailbox.status == "revoked":
        return {}
    prior = dict(mailbox.credentials_json or {})
    if not prior.get("client_id"):
        prior["client_id"] = mailbox.oauth_client_id or ""
    return prior


def renewal_issue(info, prior):
    """A partial replacement must not turn a working mailbox into a broken one."""
    from engine.adapters.google_scopes import has_calendar_scopes, has_campaign_scopes
    changed_client = bool(prior and info.get("client_id") != prior.get("client_id"))
    if (changed_client or prior.get("refresh_token") or (dedicated_id() and info.get("client_id") == dedicated_id())) \
            and not info.get("refresh_token"):
        return "missing_refresh_token"
    if prior and ((has_campaign_scopes(prior.get("scopes")) and not has_campaign_scopes(info.get("scopes")))
                  or (has_calendar_scopes(prior.get("scopes")) and not has_calendar_scopes(info.get("scopes")))):
        return "permissions_reduced"
    return None


def grant_summary(info, client_id="", *, now=None):
    """Allowlisted fields only. No personal identifiers or OAuth credentials."""
    now = now or datetime.now(timezone.utc)
    if not now.tzinfo:
        now = now.replace(tzinfo=timezone.utc)
    saved = info.get("offline_grant") or {}
    connected_id = info.get("client_id") or client_id
    audience = saved.get("audience") or _mode(connected_id)
    started = _utc(saved.get("granted_at"))
    due = _utc(saved.get("review_by"))
    state = "unknown"
    if due:
        state = "due" if due <= now else "soon" if due <= now + timedelta(days=2) else "current"
    if saved.get("declined"):
        state = "reconnect"
    destination, secret = platform_client()
    switch = bool(dedicated_id() and secret and connected_id and connected_id != destination
                  and connected_id == os.getenv("GOOGLE_CLIENT_ID", "").strip())
    return dict(audience=audience, granted_at=started.isoformat() if started else None,
                switch_available=switch, next_audience=_mode(destination) if switch else None,
                review_by=due.isoformat() if due else None, basis=saved.get("basis", "unknown"), state=state)
