"""
Google Calendar OAuth + booking API (native Attainly / Gojiberry-style).

GET  /api/calendar/status
POST /api/calendar/connect/start
GET  /api/calendar/connect/callback
GET  /api/calendar/freebusy
POST /api/calendar/book

Tokens reuse the mailbox credentials_json blob (encrypted at rest). Connect
requests Gmail + Calendar scopes so one Google account powers Unibox send
and meeting invites.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from cockpit.api.deps import get_current_user, get_ops, get_store
from engine.adapters.gmail_token_store import authorized_user_info_from_credentials, gmail_credentials_are_sendable
from engine.adapters.google_grant import platform_client, prior_grant, record_consent, renewal_issue
from engine.adapters.google_scopes import (
    GOOGLE_MAILBOX_SCOPES,
    has_calendar_scopes,
    has_campaign_scopes,
    relax_oauthlib_token_scope,
)
from engine.auth import CurrentUser
from engine.auth.mailbox_models import Mailbox
from engine.services.google_calendar import (
    CalendarApiError,
    CalendarInputError,
    CalendarNotConnected,
    CalendarOutcomeUnknown,
    CalendarSlotUnavailable,
    GoogleCalendarService,
    parse_calendar_time,
)

router = APIRouter(prefix="/api/calendar", tags=["calendar"])

_DEFAULT_LOCAL_REDIRECT = "http://127.0.0.1:8765/api/calendar/connect/callback"


class ConnectStart(BaseModel):
    client_id: str | None = None
    client_secret: str | None = None
    redirect_uri: str | None = None
    mailbox_id: str | None = None


class BookRequest(BaseModel):
    prospect_email: str
    prospect_name: str | None = None
    start_iso: str | None = None
    end_iso: str | None = None
    title: str | None = None
    description: str | None = None
    timezone: str | None = "UTC"
    create_meet: bool = True
    mailbox_id: str | None = None
    campaign_id: str | None = None
    prospect_id: str | None = None
    reply_id: str | None = None


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _production_mode() -> bool:
    return os.getenv("AUTOREACH_ENABLE_CONSOLE", "1").strip().lower() in {
        "0", "false", "no", "off",
    }


def _is_localhost(hostname: str | None) -> bool:
    return (hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}


def _resolve_oauth_credentials(
    client_id: str | None,
    client_secret: str | None,
) -> tuple[str, str]:
    resolved_id, resolved_secret = (client_id or "").strip(), (client_secret or "").strip()
    if not resolved_id and not resolved_secret:
        resolved_id, resolved_secret = platform_client()
    if not resolved_id or not resolved_secret:
        raise HTTPException(
            400,
            "client_id and client_secret are required, or set GOOGLE_CLIENT_ID "
            "and GOOGLE_CLIENT_SECRET on the server.",
        )
    return resolved_id, resolved_secret


def _resolve_redirect_uri(redirect_uri: str | None) -> str:
    uri = (redirect_uri or "").strip()
    parsed = urlparse(uri) if uri else None
    needs_public = (not uri) or (parsed is not None and _is_localhost(parsed.hostname))
    if needs_public:
        public_base = os.getenv("AUTOREACH_PUBLIC_BASE_URL", "").strip().rstrip("/")
        # Ignore placeholder / commented values that are not real http(s) bases.
        if public_base.startswith(("http://", "https://")):
            return f"{public_base}/api/calendar/connect/callback"
    if not uri:
        return _DEFAULT_LOCAL_REDIRECT
    return uri


def _validate_redirect_uri(redirect_uri: str, *, request: Request) -> None:
    parsed = urlparse(redirect_uri)
    if parsed.path != "/api/calendar/connect/callback":
        raise HTTPException(400, "redirect_uri must use the calendar callback path")

    if not _production_mode():
        if parsed.scheme == "https":
            return
        if parsed.scheme == "http" and _is_localhost(parsed.hostname):
            return
        raise HTTPException(400, "redirect_uri must be HTTPS or local HTTP")

    expected_host = request.url.hostname
    public_base = os.getenv("AUTOREACH_PUBLIC_BASE_URL", "").strip()
    if public_base:
        expected_host = urlparse(public_base).hostname or expected_host

    if parsed.scheme != "https":
        raise HTTPException(400, "redirect_uri must be HTTPS in production")
    if parsed.hostname != expected_host:
        raise HTTPException(400, "redirect_uri host must match this deployment")


def _allow_insecure_oauth_transport(redirect_uri: str) -> bool:
    parsed = urlparse(redirect_uri)
    return parsed.scheme == "http" and _is_localhost(parsed.hostname)


def _discover_email(creds) -> str | None:
    try:
        import json as _json
        import urllib.request as _req

        req = _req.Request(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {creds.token}"},
        )
        with _req.urlopen(req, timeout=5) as resp:
            return _json.loads(resp.read()).get("email")
    except Exception:
        return None


@router.get("/status")
def calendar_status(
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    return GoogleCalendarService(store=store, tenant_id=current_user.tenant_id).status()


@router.post("/connect/start")
def connect_start(
    body: ConnectStart,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    """Begin Calendar (+ Gmail) re-consent; tokens land on the mailbox row."""
    client_id, client_secret = _resolve_oauth_credentials(body.client_id, body.client_secret)
    redirect_uri = _resolve_redirect_uri(body.redirect_uri)
    _validate_redirect_uri(redirect_uri, request=request)

    target_mailbox_id = (body.mailbox_id or "").strip() or None
    if target_mailbox_id:
        m = store.get_mailbox(target_mailbox_id)
        if not m or m.tenant_id != current_user.tenant_id:
            raise HTTPException(404, "Mailbox not found")
        if m.provider != "gmail" or m.status != "active":
            raise HTTPException(409, "Choose an active Gmail mailbox to connect Calendar.")

    try:
        from google_auth_oauthlib.flow import Flow  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise HTTPException(500, f"google-auth-oauthlib not installed: {exc}")

    config = {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    flow = Flow.from_client_config(
        config, scopes=GOOGLE_MAILBOX_SCOPES, redirect_uri=redirect_uri
    )
    state = secrets.token_urlsafe(24)
    pending = request.session.get("calendar_oauth_pending", {})
    from engine.security.secrets import encrypt_text
    pending[state] = {
        "client_id": client_id,
        "client_ref": "platform" if (client_id, client_secret) == platform_client() else "custom",
        "custom_secret": None if (client_id, client_secret) == platform_client() else encrypt_text(client_secret),
        "redirect_uri": redirect_uri,
        "tenant_id": current_user.tenant_id,
        "user_id": current_user.user_id,
        "mailbox_id": target_mailbox_id,
    }
    request.session["calendar_oauth_pending"] = pending

    auth_url, _ = flow.authorization_url(
        access_type="offline",
        prompt="consent",
        include_granted_scopes="true",
        state=state,
    )
    return {
        "authorization_url": auth_url,
        "state": state,
        "scopes": list(GOOGLE_MAILBOX_SCOPES),
        "mailbox_id": target_mailbox_id,
    }


@router.get("/connect/callback")
def connect_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    store=Depends(get_store),
):
    if error:
        raise HTTPException(400, f"OAuth denied: {error}")
    pending = request.session.get("calendar_oauth_pending", {})
    ctx = pending.get(state) if state else None
    if not ctx or not code:
        raise HTTPException(400, "Invalid or expired OAuth state")
    ctx = dict(ctx)
    if ctx.get("client_ref") == "platform":
        client_id, secret = platform_client()
        if client_id != ctx["client_id"] or not secret:
            raise HTTPException(409, "Google connection settings changed. Start again.")
        ctx["client_secret"] = secret
    elif ctx.get("client_ref") == "custom":
        from engine.security.secrets import decrypt_text
        ctx["client_secret"] = decrypt_text(ctx.get("custom_secret"))

    from google_auth_oauthlib.flow import Flow  # type: ignore

    if _allow_insecure_oauth_transport(ctx["redirect_uri"]):
        os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

    config = {
        "web": {
            "client_id": ctx["client_id"],
            "client_secret": ctx["client_secret"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    # include_granted_scopes can return a superset; accept any scopes from Google.
    flow = Flow.from_client_config(
        config,
        scopes=GOOGLE_MAILBOX_SCOPES,
        redirect_uri=ctx["redirect_uri"],
        state=state,
    )
    # google-auth-oauthlib may raise ScopeChangeError when scopes expand; allow it.
    relax_oauthlib_token_scope()
    try:
        exchange = flow.fetch_token(code=code)
        creds = flow.credentials
    except Exception as exc:
        raise HTTPException(502, "Google did not complete Calendar authorization. Reconnect and try again.") from exc

    email = (_discover_email(creds) or "").strip().lower()
    if not email:
        raise HTTPException(502, "Google did not confirm an account email. No mailbox was changed.")
    mailbox_id = ctx.get("mailbox_id")
    if mailbox_id:
        existing = store.get_mailbox(mailbox_id)
        if not existing or existing.tenant_id != ctx["tenant_id"]:
            raise HTTPException(404, "Mailbox not found")
        if existing.email_address.strip().lower() != email:
            raise HTTPException(409, "Choose the same Google account as the selected Gmail mailbox.")
    else:
        existing = next(
            (m for m in store.list_mailboxes(ctx["tenant_id"]) if m.email_address.strip().lower() == email),
            None,
        )
    if existing and (existing.provider != "gmail" or existing.status != "active"):
        raise HTTPException(409, "Choose an active Gmail mailbox. Calendar cannot resume a paused mailbox.")
    existing_info = prior_grant(existing)
    info = authorized_user_info_from_credentials(
        creds,
        fallback_client_id=ctx["client_id"],
        fallback_client_secret=ctx["client_secret"],
        existing=existing_info,
    )
    record_consent(info, existing_info, exchange, now=datetime.now(timezone.utc))
    if renewal_issue(info, existing_info):
        raise HTTPException(400, "Reconnect with ongoing access and all previous permissions. No changes saved.")
    if not has_calendar_scopes(info.get("scopes")):
        raise HTTPException(400, "Calendar access requires both events and availability. Reconnect and grant both.")

    if not has_campaign_scopes(info.get("scopes")) or not gmail_credentials_are_sendable(info)[0]:
        raise HTTPException(400, "Reconnect Gmail with the permissions needed to send and read replies.")

    now = datetime.now(timezone.utc)
    if existing:
        if not store.renew_gmail(existing, user_id=ctx["user_id"], credentials_json=info,
                                 client_id=ctx["client_id"], client_secret=ctx["client_secret"]):
            raise HTTPException(409, "Choose your own Gmail connection. No changes saved.")
    else:
        store.save_mailbox(Mailbox(
            id=_new_id("mbx"), tenant_id=ctx["tenant_id"], user_id=ctx["user_id"],
            provider="gmail", email_address=email, display_name=email, created_at=now,
            credentials_json=dict(info), oauth_client_id=ctx["client_id"],
            oauth_client_secret=ctx["client_secret"], last_error=None, updated_at=now,
        ))

    pending.pop(state, None)
    request.session["calendar_oauth_pending"] = pending

    return HTMLResponse(
        f"""<html><body style="font-family:monospace;padding:24px;background:#0f1115;color:#e6e9f0">
        <h3>Google Calendar connected for {escape(email)}</h3>
        <p>You can now review availability before inviting a prospect.</p>
        <a href="/app/campaigns" style="color:#FA651E">Back to campaigns</a>
        </body></html>"""
    )


@router.get("/freebusy")
def freebusy(
    days: int = Query(default=7, ge=1, le=21),
    slot_minutes: int = Query(default=30, ge=15, le=120),
    max_slots: int = Query(default=8, ge=1, le=24),
    timezone: str = Query(default="America/New_York"),
    mailbox_id: Optional[str] = None,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    svc = GoogleCalendarService(
        store=store, tenant_id=current_user.tenant_id, mailbox_id=mailbox_id
    )
    try:
        slots = svc.list_free_slots(
            days=days,
            slot_minutes=slot_minutes,
            max_slots=max_slots,
            timezone_name=timezone,
        )
    except CalendarInputError as exc:
        raise HTTPException(400, str(exc)) from exc
    except CalendarNotConnected as exc:
        raise HTTPException(409, str(exc)) from exc
    except CalendarApiError as exc:
        raise HTTPException(502, str(exc)) from exc
    status = svc.status()
    return {
        "connected": True,
        "email": status.get("email"),
        "mailbox_id": status.get("mailbox_id"),
        "timezone": timezone,
        "slot_minutes": slot_minutes,
        "slots": [s.to_dict() for s in slots],
    }


@router.post("/book")
def book(
    body: BookRequest,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
    ops=Depends(get_ops),
):
    if not body.start_iso or not body.end_iso:
        raise HTTPException(400, "Choose a start and end time.")
    return submit_booking(body, tenant_id=current_user.tenant_id, store=store, ops=ops)


def submit_booking(body: BookRequest, *, tenant_id: str, store, ops):
    """Share one reservation and persistence path across the Calendar and Inbox APIs."""
    if bool(body.campaign_id) != bool(body.prospect_id) or (body.reply_id and not body.prospect_id):
        raise HTTPException(400, "A linked booking requires both campaign_id and prospect_id.")
    if body.campaign_id and not store.get_engagement(body.campaign_id, tenant_id=tenant_id):
        raise HTTPException(404, "Campaign not found")
    if body.prospect_id and not store.claim_booking(body.prospect_id, body.reply_id or ""):
        raise HTTPException(409, "Booking in progress or awaiting confirmation. Check Calendar before retrying.")

    # A failed lookup or explicit rejection can be retried. After an ambiguous
    # write, keep the durable claim until an operator reconciles the event.
    release = True
    try:
        prospect = None
        mailbox_id = body.mailbox_id
        if body.prospect_id:
            # This read must follow the claim. A prior request may have finished
            # between our caller's read and its attempt to acquire the claim.
            prospect = store.get_prospect(body.prospect_id)
            if not prospect or prospect.engagement_id != body.campaign_id:
                raise HTTPException(404, "Campaign prospect not found")
            if not prospect.email or prospect.email.strip().casefold() != body.prospect_email.strip().casefold():
                raise HTTPException(400, "The invitation must match the selected prospect's email.")
            if body.reply_id:
                reply = store.get_reply(body.reply_id)
                if not reply or reply.engagement_id != body.campaign_id or reply.prospect_id != prospect.id:
                    raise HTTPException(404, "Prospect reply not found")
                if reply.status == "discarded" or reply.classification.lower() not in {
                    "interested", "positive", "meeting_request", "hot",
                }:
                    raise HTTPException(400, "Choose a reply with confirmed meeting interest.")
                if not mailbox_id:
                    mailbox_id = (store.reply_origin(reply.id) or {}).get("mailbox_id")
            raw = prospect.raw or {}
            if raw.get("gcal_event_id"):
                recorded = store.get_meeting(raw["meeting_id"]) if raw.get("meeting_id") else None
                if (not recorded or recorded.engagement_id != prospect.engagement_id
                        or recorded.prospect_id != prospect.id or recorded.status == "cancelled"):
                    raise HTTPException(409, "Existing Calendar details need review. Check the event before booking.")
                return {
                    "ok": True, "already_booked": True,
                    "meeting_id": raw.get("meeting_id"),
                    "gcal_event_id": raw["gcal_event_id"],
                    "event_id": raw["gcal_event_id"],
                    "meet_link": raw.get("meet_link"),
                    "gcal_html_link": raw.get("gcal_html_link"),
                    "html_link": raw.get("gcal_html_link"),
                    "meeting_booked_at": raw.get("meeting_booked_at"),
                    "start_iso": raw.get("meeting_start_iso"),
                    "end_iso": raw.get("meeting_end_iso"),
                }
            if prospect.status in {"unsubscribed", "bounced", "dead"} or store.address_suppressed(
                prospect.engagement_id, prospect.email
            ):
                raise HTTPException(409, "This contact is suppressed. No invitation was created.")

        svc = GoogleCalendarService(store=store, tenant_id=tenant_id, mailbox_id=mailbox_id)
        tz = body.timezone or "UTC"
        start, end = body.start_iso, body.end_iso
        if not start:
            if end:
                raise HTTPException(400, "A meeting end time requires a start time.")
            slots = svc.list_free_slots(days=7, slot_minutes=30, max_slots=1, timezone_name=tz)
            if not slots:
                raise HTTPException(409, "No open Calendar slots in the next 7 days.")
            start, end = slots[0].start, slots[0].end
        elif not end:
            start = parse_calendar_time(start, default_tz=tz)
            end = start + timedelta(minutes=30)

        booked = svc.book_event(
            prospect_email=body.prospect_email,
            prospect_name=body.prospect_name or "",
            start_iso=start,
            end_iso=end,
            title=body.title or "",
            description=body.description or "",
            timezone_name=tz,
            create_meet=body.create_meet,
        )
        release = False
        result = {
            "ok": True,
            "meeting_id": None,
            "gcal_event_id": booked.event_id,
            "gcal_html_link": booked.html_link,
            **booked.to_dict(),
        }
        if prospect:
            try:
                meeting = ops.book_meeting(
                    engagement_id=prospect.engagement_id,
                    prospect_id=prospect.id,
                    scheduled_for=parse_calendar_time(booked.start_iso),
                    reply_id=body.reply_id,
                    notes=f"gcal_event_id={booked.event_id}; meet_link={booked.meet_link}; html_link={booked.html_link}",
                )
                metadata = {
                    "meeting_id": meeting.id,
                    "meeting_booked_at": meeting.booked_at.isoformat(),
                    "meeting_start_iso": booked.start_iso,
                    "meeting_end_iso": booked.end_iso,
                    "gcal_event_id": booked.event_id,
                    "gcal_html_link": booked.html_link,
                    "meet_link": booked.meet_link,
                }
                latest = store.get_prospect(prospect.id)
                store.save_prospect(replace(latest, raw={**(latest.raw or {}), **metadata}))
                result.update(metadata)
            except Exception as exc:
                raise CalendarOutcomeUnknown(
                    f"Google created event {booked.event_id}, but local recording failed. Check Calendar before retrying."
                ) from exc
        release = True
        return result
    except CalendarInputError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (CalendarNotConnected, CalendarSlotUnavailable) as exc:
        raise HTTPException(409, str(exc)) from exc
    except CalendarOutcomeUnknown as exc:
        release = False
        raise HTTPException(502, str(exc)) from exc
    except CalendarApiError as exc:
        raise HTTPException(502, str(exc)) from exc
    finally:
        if release and body.prospect_id:
            store.release_booking(body.prospect_id)
