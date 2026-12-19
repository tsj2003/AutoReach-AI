"""
M4 — Mailboxes REST API (BYOC OAuth).

GET    /api/mailboxes
POST   /api/mailboxes/connect/start    — platform env creds or BYOC body → Google consent URL
GET    /api/mailboxes/connect/callback — handles OAuth callback, stores mailbox
DELETE /api/mailboxes/{id}             — disconnect

BYOC still works when the body supplies client_id + client_secret. When omitted,
connect/start falls back to GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET from env.
"""

from __future__ import annotations

from engine.services.mailbox_health import effective_daily_cap

import base64
import json
import logging
import os
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, StrictBool

from cockpit.api.deps import get_current_user, get_store
from cockpit.api.ratelimit import rate_limit
from engine.storage import reply_monitor
from cockpit.services.launch_checklist import mailbox_ready_for_campaign
from engine.auth import CurrentUser
from engine.auth.mailbox_models import Mailbox
from engine.adapters.google_grant import dedicated_id, grant_summary, platform_client, prior_grant, record_consent, renewal_issue
from engine.adapters.gmail_token_store import (
    authorized_user_info_from_credentials,
    gmail_credentials_are_sendable,
)
from engine.adapters.google_scopes import (
    CALENDAR_REQUIRED_SCOPES, GOOGLE_MAILBOX_SCOPES, has_calendar_scopes, has_campaign_scopes,
    relax_oauthlib_token_scope,
)

router = APIRouter(prefix="/api/mailboxes", tags=["mailboxes"])
log = logging.getLogger(__name__)

_SCOPES = list(GOOGLE_MAILBOX_SCOPES)
_GMAIL_ONLY = [s for s in _SCOPES if s not in CALENDAR_REQUIRED_SCOPES]

_DEFAULT_LOCAL_REDIRECT = "http://127.0.0.1:8765/api/mailboxes/connect/callback"
_OAUTH_ERROR_REDIRECT = "/app/operations/mailboxes"


def _oauth_error_redirect(error: str) -> RedirectResponse:
    """Send OAuth failures to Mailboxes with a query the UI can explain."""
    reason = (error or "unknown").strip() or "unknown"
    query = urlencode({"error": reason, "oauth_error": reason})
    return RedirectResponse(url=f"{_OAUTH_ERROR_REDIRECT}?{query}", status_code=303)


def _oauth_success_redirect(*, has_refresh_token: bool) -> RedirectResponse:
    query = {"connected": "1"}
    if not has_refresh_token:
        query["warning"] = "missing_refresh_token"
    return RedirectResponse(
        url=f"{_OAUTH_ERROR_REDIRECT}?{urlencode(query)}",
        status_code=303,
    )



_OAUTH_STATE_TTL_SEC = 15 * 60


def encode_mailbox_oauth_state(ctx: dict) -> str:
    """Self-contained OAuth state so callback works on any gunicorn worker.

    Session cookies are signed with a per-process secret when
    AUTOREACH_SESSION_SECRET is unset, so worker A cannot read worker B's
    pending map. Google echoes this state on the callback GET.
    """
    env_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    payload = {
        "client_id": (ctx.get("client_id") or "").strip(),
        "redirect_uri": (ctx.get("redirect_uri") or "").strip(),
        "tenant_id": ctx.get("tenant_id"),
        "user_id": ctx.get("user_id"),
        "mailbox_id": ctx.get("mailbox_id"),
        "gmail_only": bool(ctx.get("gmail_only")),
        "exp": int(time.time()) + _OAUTH_STATE_TTL_SEC,
        "nonce": secrets.token_urlsafe(8),
    }
    secret = (ctx.get("client_secret") or "").strip()
    if dedicated_id() and payload["client_id"] == dedicated_id() and secret == platform_client()[1]:
        payload["mail_project"] = True
    elif secret and secret != env_secret:
        payload["client_secret"] = secret
    else:
        payload["client_secret_from_env"] = True
    raw = json.dumps(payload, separators=(",", ":"))
    from engine.security.secrets import encrypt_text

    token = encrypt_text(raw) or raw
    return base64.urlsafe_b64encode(token.encode("utf-8")).decode("ascii")


def decode_mailbox_oauth_state(state: str | None) -> dict | None:
    if not state:
        return None
    try:
        token = base64.urlsafe_b64decode(state.encode("ascii")).decode("utf-8")
    except Exception:
        return None
    from engine.security.secrets import decrypt_text

    try:
        raw = decrypt_text(token)
    except Exception:
        return None
    try:
        data = json.loads(raw or "")
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if int(data.get("exp") or 0) < int(time.time()):
        return None
    if data.get("mail_project"):
        if not dedicated_id() or data.get("client_id") != dedicated_id():
            return None
        data["client_secret"] = platform_client()[1]
    elif data.get("client_secret_from_env"):
        data["client_secret"] = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    return data


def _resolve_pending_ctx(request: Request, state: str | None) -> dict | None:
    pending = request.session.get("mailbox_oauth_pending", {})
    ctx = pending.get(state) if state else None
    if ctx:
        return ctx
    return decode_mailbox_oauth_state(state)


def _pending_ctx_error(ctx: dict | None, code: str | None) -> str | None:
    if not ctx or not code:
        return "invalid_or_expired_state"
    if not (ctx.get("client_id") or "").strip() or not (ctx.get("client_secret") or "").strip():
        return "missing_client_secret"
    if not (ctx.get("redirect_uri") or "").strip():
        return "redirect_uri_mismatch"
    return None


def _mailbox_oauth_error_code(exc: BaseException) -> str:
    text = str(exc or "").lower()
    if "scope has changed" in text:
        return "scope_mismatch"
    if "redirect_uri" in text:
        return "redirect_uri_mismatch"
    if "invalid_client" in text or "unauthorized_client" in text:
        return "invalid_client_secret"
    if "invalid_grant" in text:
        return "invalid_or_expired_code"
    if "fernet" in text or "invalidtoken" in text:
        return "credential_encryption_failed"
    if "refresh_token" in text:
        return "missing_refresh_token"
    return "token_exchange_failed"


def _google_flow(*, client_id: str, client_secret: str, redirect_uri: str, state: str | None = None,
                 gmail_only: bool = False):
    from google_auth_oauthlib.flow import Flow  # type: ignore

    config = {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    kwargs: dict = {"scopes": _GMAIL_ONLY if gmail_only else _SCOPES, "redirect_uri": redirect_uri}
    if state is not None:
        kwargs["state"] = state
    return Flow.from_client_config(config, **kwargs)


class ConnectStart(BaseModel):
    mailbox_id: str | None = None
    # Older clients requested both. The dashboard explicitly chooses the smaller scope set by default.
    gmail_only: StrictBool = False
    client_id: str | None = None
    client_secret: str | None = None
    redirect_uri: str | None = None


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
    """Prefer body credentials (BYOC); otherwise platform Google OAuth env vars."""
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
    """Use body redirect, or production public base when localhost/default is omitted."""
    uri = (redirect_uri or "").strip()
    parsed = urlparse(uri) if uri else None
    needs_public = (not uri) or (parsed is not None and _is_localhost(parsed.hostname))
    if needs_public:
        public_base = os.getenv("AUTOREACH_PUBLIC_BASE_URL", "").strip().rstrip("/")
        # Ignore placeholder / commented values that are not real http(s) bases.
        if public_base.startswith(("http://", "https://")):
            return f"{public_base}/api/mailboxes/connect/callback"
    if not uri:
        return _DEFAULT_LOCAL_REDIRECT
    return uri


def _validate_redirect_uri(redirect_uri: str, *, request: Request) -> None:
    parsed = urlparse(redirect_uri)
    if parsed.path != "/api/mailboxes/connect/callback":
        raise HTTPException(400, "redirect_uri must use the mailbox callback path")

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


def _mailbox_to_dict(m: Mailbox) -> dict:
    creds = dict(m.credentials_json or {})
    refresh = str(creds.get("refresh_token") or "").strip()
    token = str(creds.get("token") or creds.get("access_token") or "").strip()
    return {
        "id": m.id, "email_address": m.email_address, "provider": m.provider,
        "display_name": m.display_name, "status": m.status,
        "max_emails_per_day": effective_daily_cap(m),
        "configured_max_emails_per_day": m.max_emails_per_day,
        "emails_sent_today": m.emails_sent_today,
        "warmup_day": m.warmup_day, "reputation_score": m.reputation_score,
        "last_error": m.last_error,
        "has_refresh_token": bool(refresh),
        "calendar_connected": has_calendar_scopes(creds.get("scopes")),
        "grant": grant_summary(creds, m.oauth_client_id),
        "ready_for_campaign": mailbox_ready_for_campaign(m),
        "has_access_token": bool(token),
        "token_scope_count": len(creds.get("scopes") or []),
    }


@router.get("")
def list_mailboxes(
    response: Response,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    response.headers["Cache-Control"] = "no-store"
    boxes = [m for m in store.list_mailboxes(current_user.tenant_id) if m.status != "revoked"]
    status = reply_monitor.summaries(store, current_user, boxes)
    return [{**_mailbox_to_dict(m), "monitor": status.get(m.id)} for m in boxes]


class MonitorChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class MonitorCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: StrictBool


def _monitor_sender(store, user, mailbox_id, *, enabling=True):
    mailbox = store.get_mailbox(mailbox_id)
    owner = store.get_user(user.user_id)
    if (not user.is_owner() or not owner or not owner.is_active or owner.role != "owner"
            or owner.tenant_id != user.tenant_id or not mailbox or mailbox.tenant_id != user.tenant_id
            or mailbox.user_id != user.user_id or mailbox.provider != "gmail" or mailbox.status == "revoked"):
        raise HTTPException(404, "Select a Gmail account you own in this workspace.")
    if enabling:
        if not reply_monitor.heartbeat(store):
            raise HTTPException(409, "Background checks aren’t running. Refresh or use a manual check.")
        if not mailbox_ready_for_campaign(mailbox) or not (mailbox.credentials_json or {}).get("refresh_token"):
            raise HTTPException(409, "Choose an active Gmail sender with ongoing access to read replies.")
    return mailbox


@router.post("/{mailbox_id}/monitor")
def monitor(mailbox_id: str, body: MonitorChoice, user=Depends(get_current_user), store=Depends(get_store)):
    sender = _monitor_sender(store, user, mailbox_id, enabling=body.enabled)
    if not reply_monitor.set_enabled(store, sender, user, body.enabled):
        raise HTTPException(409, "This mailbox changed. Refresh before trying again.")
    return {"enabled": body.enabled}


@router.post("/{mailbox_id}/monitor/check", status_code=202,
             dependencies=[Depends(rate_limit("reply-monitor-check", limit=6, window_seconds=300))])
def check_monitor(mailbox_id: str, body: MonitorCheck, user=Depends(get_current_user), store=Depends(get_store)):
    sender = _monitor_sender(store, user, mailbox_id)
    if not body.confirmed or not reply_monitor.request_check(store, sender, user):
        raise HTTPException(409, "Enable checks and choose a sender with a replied test. Wait five minutes between checks.")
    return {"state": "requested"}


@router.post("/connect/start")
def connect_start(
    body: ConnectStart,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    client_id, client_secret = _resolve_oauth_credentials(body.client_id, body.client_secret)
    redirect_uri = _resolve_redirect_uri(body.redirect_uri)
    _validate_redirect_uri(redirect_uri, request=request)

    # M5: enforce plan mailbox cap.
    from engine.policies import get_plan_limits
    store = request.app.state.store
    limits = get_plan_limits(current_user.plan)
    existing = store.list_mailboxes(current_user.tenant_id)
    active = [m for m in existing if m.status != "revoked"]
    target = None
    if body.mailbox_id:
        target = next((m for m in active if m.id == body.mailbox_id and m.provider == "gmail"
                       and (m.user_id == current_user.user_id or (not m.user_id and current_user.is_owner()))), None)
        if not target:
            raise HTTPException(404, "Choose your own connected Gmail account to reconnect.")
        if body.gmail_only and has_calendar_scopes((target.credentials_json or {}).get("scopes")):
            raise HTTPException(409, "Calendar is already connected. Refresh and review both permissions.")
    elif len(active) >= limits.max_mailboxes:
        raise HTTPException(
            403,
            f"Plan '{limits.plan}' allows {limits.max_mailboxes} mailbox(es). Upgrade to add more.",
        )

    try:
        flow = _google_flow(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            gmail_only=body.gmail_only,
        )
    except Exception as exc:  # pragma: no cover
        raise HTTPException(500, f"google-auth-oauthlib not installed: {exc}")

    pending_ctx = {
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "tenant_id": current_user.tenant_id,
        "user_id": current_user.user_id,
        "mailbox_id": target.id if target else None,
        "gmail_only": body.gmail_only,
    }
    state = encode_mailbox_oauth_state(pending_ctx)

    # The existing cross-worker state already holds the reference to the
    # configured client. No client credentials in the browser's session.
    request.session.pop("mailbox_oauth_pending", None)

    auth_url, _ = flow.authorization_url(
        access_type="offline", prompt="consent", state=state,
        **({"login_hint": target.email_address} if target else {}),
    )
    return {"authorization_url": auth_url, "state": state}


@router.get("/connect/callback")
def connect_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    store=Depends(get_store),
):
    if error:
        return _oauth_error_redirect(error)
    pending = request.session.get("mailbox_oauth_pending", {})
    ctx = _resolve_pending_ctx(request, state)
    ctx_error = _pending_ctx_error(ctx, code)
    if ctx_error:
        if ctx_error == "missing_client_secret":
            log.error("mailbox OAuth callback missing client credentials")
        return _oauth_error_redirect(ctx_error)

    client_id = (ctx.get("client_id") or "").strip()
    client_secret = (ctx.get("client_secret") or "").strip()
    # Must match the authorize-time redirect_uri stored in session — never re-resolve.
    redirect_uri = (ctx.get("redirect_uri") or "").strip()

    try:
        if _allow_insecure_oauth_transport(redirect_uri):
            os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
        # Google often adds userinfo.profile / previously granted scopes.
        relax_oauthlib_token_scope()
        flow = _google_flow(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            state=state,
            gmail_only=bool(ctx.get("gmail_only")),
        )
        exchange = flow.fetch_token(code=code)
        creds = flow.credentials

        email = (_discover_email(creds) or "").strip().lower()
        if not email:
            return _oauth_error_redirect("account_email_unavailable")
        existing = _mailbox_for_email(store, ctx["tenant_id"], email)
        target_id = ctx.get("mailbox_id")
        if target_id and (not existing or existing.id != target_id or existing.status == "revoked"
                          or existing.provider != "gmail" or existing.user_id not in (None, ctx["user_id"])):
            return _oauth_error_redirect("wrong_account")
        existing_info = prior_grant(existing)
        info = authorized_user_info_from_credentials(
            creds,
            fallback_client_id=client_id,
            fallback_client_secret=client_secret,
            existing=existing_info,
        )
        now = datetime.now(timezone.utc)
        record_consent(info, existing_info, exchange, now=now)
        if ctx.get("gmail_only") and not has_campaign_scopes(info.get("scopes")):
            return _oauth_error_redirect("permissions_reduced")
        issue = renewal_issue(info, existing_info)
        if issue:
            return _oauth_error_redirect(issue)
        sendable, _reason = gmail_credentials_are_sendable(info)
        if not sendable:
            return _oauth_error_redirect("missing_refresh_token")
        if existing and existing.status != "revoked":
            # Partial update. The operator may have paused it or sent mail during consent.
            if not store.renew_gmail(existing, user_id=ctx["user_id"], credentials_json=info,
                                     client_id=client_id, client_secret=client_secret):
                return _oauth_error_redirect("wrong_account")
        elif existing:
            mailbox = Mailbox(
                id=existing.id,
                tenant_id=existing.tenant_id,
                user_id=existing.user_id or ctx["user_id"],
                provider="gmail",
                email_address=email,
                display_name=existing.display_name or email,
                credentials_json=dict(info),
                oauth_client_id=client_id,
                oauth_client_secret=client_secret,
                max_emails_per_day=existing.max_emails_per_day,
                emails_sent_today=existing.emails_sent_today,
                last_send_reset=existing.last_send_reset,
                warmup_day=existing.warmup_day,
                status="active",
                reputation_score=existing.reputation_score,
                last_error=None,
                created_at=existing.created_at,
                updated_at=now,
            )
        else:
            mailbox = Mailbox(
                id=_new_id("mbx"),
                tenant_id=ctx["tenant_id"],
                user_id=ctx["user_id"],
                provider="gmail",
                email_address=email,
                display_name=email,
                credentials_json=dict(info),
                oauth_client_id=client_id,
                oauth_client_secret=client_secret,
                status="active",
                created_at=now, updated_at=now,
            )
        if not existing or existing.status == "revoked":
            store.save_mailbox(mailbox)
        has_refresh = bool(str(info.get("refresh_token") or "").strip())
    except Exception as exc:
        log.exception("mailbox OAuth callback failed")
        return _oauth_error_redirect(_mailbox_oauth_error_code(exc))

    pending.pop(state, None)
    request.session["mailbox_oauth_pending"] = pending
    return _oauth_success_redirect(has_refresh_token=has_refresh)


@router.delete("/{mailbox_id}", status_code=204)
def disconnect_mailbox(
    mailbox_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    m = store.get_mailbox(mailbox_id)
    if not m or m.tenant_id != current_user.tenant_id:
        raise HTTPException(404, "Mailbox not found")
    if not store.disconnect_mailbox(mailbox_id, current_user.tenant_id):
        raise HTTPException(404, "Mailbox not found")


@router.post("/{mailbox_id}/pause")
def pause_mailbox(
    mailbox_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    """Pilot kill switch — router will not send from a paused mailbox."""
    m = store.get_mailbox(mailbox_id)
    if not m or m.tenant_id != current_user.tenant_id:
        raise HTTPException(404, "Mailbox not found")
    if m.status == "revoked":
        raise HTTPException(400, "Mailbox is revoked — reconnect instead")
    store.update_mailbox_status(mailbox_id, status="paused", last_error="paused by operator")
    return {"ok": True, "id": mailbox_id, "status": "paused"}


@router.post("/{mailbox_id}/resume")
def resume_mailbox(
    mailbox_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    m = store.get_mailbox(mailbox_id)
    if not m or m.tenant_id != current_user.tenant_id:
        raise HTTPException(404, "Mailbox not found")
    if m.status == "revoked":
        raise HTTPException(400, "Mailbox is revoked — reconnect instead")
    store.update_mailbox_status(mailbox_id, status="active", last_error=None)
    return {"ok": True, "id": mailbox_id, "status": "active"}



def _mailbox_for_email(store, tenant_id: str, email: str):
    wanted = (email or "").strip().lower()
    if not wanted:
        return None
    for mailbox in store.list_mailboxes(tenant_id):
        if (mailbox.email_address or "").strip().lower() == wanted:
            return mailbox
    return None


def _discover_email(creds):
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
