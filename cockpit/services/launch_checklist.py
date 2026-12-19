"""Pilot campaign launch checklist for internal operators."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from engine.adapters.gmail_token_store import gmail_credentials_are_sendable
from engine.adapters.google_scopes import has_campaign_scopes
from engine.services.csv_ingest import EMAIL_RE


def mailbox_ready_for_campaign(mailbox) -> bool:
    """Saved configuration only. Google may have revoked or expired a grant."""
    info = mailbox.credentials_json or {}
    return (
        mailbox.status == "active"
        and mailbox.provider == "gmail"
        and has_campaign_scopes(info.get("scopes"))
        and gmail_credentials_are_sendable(info)[0]
    )


class LaunchChecklistItem(BaseModel):
    key: str
    label: str
    passed: bool
    detail: str


class LaunchChecklistResult(BaseModel):
    tenant_id: str
    campaign_id: str
    is_launch_ready: bool
    audience_revision: str = ""
    items: list[LaunchChecklistItem] = Field(default_factory=list)


class PilotLaunchChecklist:
    """Evaluates whether a tenant-scoped campaign is safe to launch."""

    def __init__(self, *, store: Any) -> None:
        self._store = store

    def evaluate(self, *, tenant_id: str, campaign_id: str) -> LaunchChecklistResult:
        engagement = self._store.get_engagement(campaign_id, tenant_id=tenant_id)
        if engagement is None or engagement.status == "cancelled":
            items = [
                LaunchChecklistItem(
                    key="campaign_scope",
                    label="Campaign ownership",
                    passed=False,
                    detail="The campaign is archived or unavailable.",
                )
            ]
            return LaunchChecklistResult(
                tenant_id=tenant_id,
                campaign_id=campaign_id,
                is_launch_ready=False,
                items=items,
            )

        metadata = dict(getattr(engagement, "metadata", {}) or {})
        domain = (metadata.get("deliverability_preflight") or {}).get("domain", "")
        contacts = self._contactable_prospects_item(campaign_id)
        items = [
            self._dns_item(metadata),
            self._client_cure_item(metadata, engagement.offer),
            self._mailbox_item(tenant_id, domain),
            self._budget_item(engagement),
            self._signal_matrix_item(metadata, contacts.passed),
            self._hitl_item(campaign_id),
            contacts,
        ]
        return LaunchChecklistResult(
            tenant_id=tenant_id,
            campaign_id=campaign_id,
            is_launch_ready=all(item.passed for item in items),
            audience_revision=self._store.audience_revision(campaign_id),
            items=items,
        )

    def activate_if_ready(
        self, *, tenant_id: str, campaign_id: str, operator_id: str,
        permission_confirmed: bool, contact_count: int, audience_revision: str,
    ) -> LaunchChecklistResult:
        result = self.evaluate(tenant_id=tenant_id, campaign_id=campaign_id)
        if not result.is_launch_ready:
            return result

        if not permission_confirmed or not self._store.activate_audience(
            campaign_id, tenant_id=tenant_id, operator_id=operator_id, expected_contacts=contact_count,
            expected_revision=audience_revision,
        ):
            result.is_launch_ready = False
            result.items.append(LaunchChecklistItem(
                key="permission", label="Confirm recipients", passed=False,
                detail="Refresh the campaign and confirm permission to email the current contact list.",
            ))
        return result

    @staticmethod
    def _dns_item(metadata: dict[str, Any]) -> LaunchChecklistItem:
        preflight = dict(metadata.get("deliverability_preflight") or {})
        passed = preflight.get("is_safe_to_send") is True and bool(preflight.get("domain"))
        detail = "SPF and DMARC records checked." if passed else "Check SPF and DMARC for the sending domain."
        problems = preflight.get("warnings") if passed else preflight.get("failure_reasons")
        if problems:
            detail += " " + " ".join(str(problem) for problem in problems)
        return LaunchChecklistItem(
            key="dns_preflight",
            label="Deliverability preflight",
            passed=passed,
            detail=detail,
        )

    @staticmethod
    def _client_cure_item(metadata: dict[str, Any], offer: str) -> LaunchChecklistItem:
        client_cure = str(metadata.get("client_cure") or offer or "").strip()
        return LaunchChecklistItem(
            key="client_cure",
            label="Campaign offer",
            passed=bool(client_cure),
            detail=(
                "Offer provided." if client_cure else "Describe what you offer the recipient."
            ),
        )

    def _mailbox_item(self, tenant_id: str, domain: str) -> LaunchChecklistItem:
        list_mailboxes = getattr(self._store, "list_mailboxes", None)
        mailboxes = list(list_mailboxes(tenant_id)) if callable(list_mailboxes) else []
        usable = [mb for mb in mailboxes if mailbox_ready_for_campaign(mb)]
        if domain:
            usable = [
                mb for mb in usable if mb.email_address.rpartition("@")[2].lower() == domain.lower()
            ]
        return LaunchChecklistItem(
            key="mailbox_ready",
            label="Saved Gmail permissions",
            passed=bool(usable),
            detail=(
                f"{len(usable)} active mailbox(es) with permissions on file. Check Google access before sending."
                if usable else "Connect active Gmail with permission to send and read replies on the checked domain."
            ),
        )

    @staticmethod
    def _budget_item(engagement: Any) -> LaunchChecklistItem:
        budget = getattr(engagement, "monthly_budget_cents", None)
        passed = isinstance(budget, int) and budget > 0
        return LaunchChecklistItem(
            key="budget_guardrail",
            label="Budget guardrail",
            passed=passed,
            detail=(
                f"Monthly budget set to {budget} cents."
                if passed else "Set a positive monthly budget before launch."
            ),
        )

    @staticmethod
    def _signal_matrix_item(metadata: dict[str, Any], has_contacts: bool) -> LaunchChecklistItem:
        matrix = dict(metadata.get("signal_matrix") or {})
        allowed = matrix.get("allowed_signal_types") or []
        signals = isinstance(allowed, list) and len(allowed) > 0
        return LaunchChecklistItem(
            key="signal_matrix",
            label="Audience source",
            passed=signals or has_contacts,
            detail=(
                f"{len(allowed)} allowed signal type(s) configured."
                if signals else "Using your contact list." if has_contacts else "Add contacts or select a signal source."
            ),
        )

    def _hitl_item(self, campaign_id: str) -> LaunchChecklistItem:
        agents = list(self._store.list_agents(campaign_id))
        configured = [
            agent for agent in agents
            if "hitl_threshold" in dict(getattr(agent, "config", {}) or {})
        ]
        return LaunchChecklistItem(
            key="hitl_configured",
            label="Approval workflow",
            passed=bool(configured),
            detail=(
                "Human approval threshold is configured."
                if configured else "Configure manual approval before launch."
            ),
        )

    def _contactable_prospects_item(self, campaign_id: str) -> LaunchChecklistItem:
        # Read only as far as the first eligible address. Suppressed rows may
        # fill the first page of a large import.
        cursor = None
        while True:
            prospects, cursor = self._store.list_prospects_cursor(campaign_id, cursor=cursor, limit=250)
            passed = any(
                p.status in {"new", "contacted"}
                and EMAIL_RE.fullmatch((p.email or "").strip())
                and not self._store.address_suppressed(campaign_id, p.email)
                for p in prospects
            )
            if passed or not cursor:
                break
        return LaunchChecklistItem(
            key="contactable_prospects",
            label="Contactable prospects",
            passed=passed,
            detail=(
                "At least one eligible email address is available."
                if passed else "Import or add a contact with a usable, unsuppressed email address."
            ),
        )
