"""
M4 — DbTokenStore: database-backed Gmail credentials.

Implements the same `GmailTokenStore` protocol as JsonFileTokenStore, but
reads/writes credentials from the `mailboxes` table instead of disk. This is
the multi-tenant unlock: each customer's mailbox row carries its own OAuth
credentials, refreshed independently.

Because RealGmailSendAdapter already accepts any `GmailTokenStore`, this drops
in with zero adapter changes.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from engine.adapters.gmail_token_store import (
    MISSING_REFRESH_TOKEN_ERROR,
    TokenInvalid,
    TokenUnavailable,
    authorized_user_info_from_credentials,
    build_google_credentials,
    gmail_credentials_are_sendable,
)
from engine.adapters.google_scopes import GOOGLE_MAILBOX_SCOPES

logger = logging.getLogger(__name__)


class DbTokenStore:
    """Per-mailbox token store backed by the engine's Store."""

    def __init__(self, *, store, mailbox_id: str, read_only: bool = False) -> None:
        self._store = store
        self._mailbox_id = mailbox_id
        # Diagnostics must not revoke a sender, clear a pause or overwrite a
        # newer grant on an unsuccessful provider check.
        self._read_only = read_only
        self._loaded = None

    @property
    def mailbox_id(self) -> str:
        return self._mailbox_id

    def load(self) -> "object":
        mailbox = self._store.get_mailbox(self._mailbox_id)
        self._loaded = mailbox
        if mailbox is None:
            raise TokenUnavailable(f"mailbox not found: {self._mailbox_id}")
        if mailbox.status == "revoked":
            raise TokenInvalid(mailbox.last_error or "mailbox marked revoked")
        if not mailbox.credentials_json:
            raise TokenUnavailable(f"mailbox {self._mailbox_id} has no credentials")

        info = dict(mailbox.credentials_json)
        info.setdefault("token_uri", "https://oauth2.googleapis.com/token")
        info.setdefault("client_id", mailbox.oauth_client_id or "")
        info.setdefault("client_secret", mailbox.oauth_client_secret or "")
        ok, reason = gmail_credentials_are_sendable(info)
        if not ok:
            self._record_send_error(reason)
            raise TokenInvalid(reason)

        try:
            from google.auth.exceptions import RefreshError  # type: ignore
            from google.auth.transport.requests import Request  # type: ignore
            creds = build_google_credentials(
                info, scopes=info.get("scopes") or list(GOOGLE_MAILBOX_SCOPES)
            )
        except Exception as exc:  # pragma: no cover
            detail = str(exc or "")
            if "refresh_token" in detail.lower():
                reason = MISSING_REFRESH_TOKEN_ERROR
            else:
                reason = f"gmail credentials unusable: {type(exc).__name__}"
            self._record_send_error(reason)
            raise TokenInvalid(reason) from exc

        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError as exc:
                message = "Google could not renew access. Reconnect this mailbox."
                denied = any(isinstance(part, dict) and part.get("error") == "invalid_grant" for part in exc.args)
                if denied and not self._read_only:
                    # Avoid trying a permanently declined refresh token on every scheduled pass.
                    info["offline_grant"] = {**(info.get("offline_grant") or {}), "declined": True}
                    self._store.finish_gmail_refresh(mailbox, credentials_json=info, error=message)
                else:
                    self._record_send_error(message)
                raise TokenInvalid(message) from exc
            if not self._save_if_current(creds):
                raise TokenInvalid("Mailbox authorization changed during refresh. Check the connection again.")
        elif creds.expired:
            self._record_send_error(MISSING_REFRESH_TOKEN_ERROR)
            raise TokenInvalid(MISSING_REFRESH_TOKEN_ERROR)

        return creds

    def save(self, credentials: "object") -> None:
        self._save_if_current(credentials)

    def _save_if_current(self, credentials: "object") -> bool:
        if self._read_only:
            return True
        mailbox = self._loaded or self._store.get_mailbox(self._mailbox_id)
        if mailbox is None:
            return False
        info = authorized_user_info_from_credentials(
            credentials,
            fallback_client_id=mailbox.oauth_client_id or "",
            fallback_client_secret=mailbox.oauth_client_secret or "",
            existing=dict(mailbox.credentials_json or {}),
        )
        if mailbox.oauth_client_id and info.get("client_id") != mailbox.oauth_client_id:
            return False
        saved = self._store.finish_gmail_refresh(mailbox, credentials_json=info)
        if saved:
            from dataclasses import replace
            self._loaded = replace(mailbox, credentials_json=dict(info))
        return saved

    def _record_send_error(self, reason: str) -> None:
        if self._read_only:
            return
        mailbox = self._loaded or self._store.get_mailbox(self._mailbox_id)
        if mailbox is None:
            return
        self._store.finish_gmail_refresh(mailbox, error=reason or "")

    def mark_invalid(self, reason: str) -> None:
        if self._read_only:
            return
        mailbox = self._loaded or self._store.get_mailbox(self._mailbox_id)
        if mailbox:
            self._store.finish_gmail_refresh(mailbox, error=reason, revoke=True)

    def is_invalid(self) -> bool:
        mailbox = self._store.get_mailbox(self._mailbox_id)
        return mailbox is not None and mailbox.status == "revoked"
