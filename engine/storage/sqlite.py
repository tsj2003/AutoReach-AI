"""
SQLite (and Postgres) storage for the engine, via SQLAlchemy Core.
Multi-tenant from M1: every table has an optional `tenant_id` column.
Single-operator usage passes `tenant_id=None` and all queries still work.
"""

from __future__ import annotations

import json as _json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Iterator, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    BigInteger,
    case,
    Column,
    DateTime,
    Engine,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection

from engine.auth.models import Tenant, User
from engine.policies.plan_limits import CampaignLimitExceeded, effective_plan, get_plan_limits
from engine.core.types import (
    Account,
    Agent,
    CostEntry,
    Engagement,
    Event,
    EventKind,
    Job,
    JobKind,
    Meeting,
    Prospect,
    Reply,
)
from engine.security.secrets import decrypt_json_blob, decrypt_text, encrypt_json_blob, encrypt_text

# ─────────────────────────────────────────────────────────────────────────────
# Schema
# ─────────────────────────────────────────────────────────────────────────────

metadata = MetaData()

# Older releases created this same table lazily. Use the normal startup lock
# before serving traffic, so heartbeats and reply cursors only read/write data.
kv_store = Table(
    "autoreach_kv_store", metadata,
    Column("key", String(255), primary_key=True),
    Column("value_text", Text, nullable=False),
    Column("updated_at", String(64), nullable=False),
)

# ── Auth tables (M1) ─────────────────────────────────────────────────────────

tenants_table = Table(
    "tenants",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("plan", String, nullable=False, default="free"),
    Column("trial_ends_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

users_table = Table(
    "users",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("email", String, nullable=False, index=True),
    Column("password_hash", String, nullable=False),
    Column("full_name", String, nullable=False, default=""),
    Column("role", String, nullable=False, default="member"),
    Column("is_active", Boolean, nullable=False, default=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

# ── Engine tables ─────────────────────────────────────────────────────────────

engagements_table = Table(
    "engagements",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=True, index=True),   # M1: nullable for backward compat
    Column("customer_name", String, nullable=False),
    Column("offer", Text, nullable=False),
    Column("icp_description", Text, nullable=False),
    Column("icp_filters", JSON, nullable=False, default=dict),
    Column("booking_url", String, nullable=True),
    Column("monthly_meeting_target", Integer, nullable=True),
    Column("price_per_outcome_cents", Integer, nullable=True),
    Column("monthly_budget_cents", Integer, nullable=True),
    Column("status", String, nullable=False, default="active"),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("metadata_json", JSON, nullable=False, default=dict),
)


prospects_table = Table(
    "prospects",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=True, index=True),
    Column("engagement_id", String, nullable=False, index=True),
    Column("email", String, nullable=True, index=True),
    Column("full_name", String, nullable=True),
    Column("company", String, nullable=True),
    Column("title", String, nullable=True),
    Column("raw", JSON, nullable=False, default=dict),
    Column("research", JSON, nullable=False, default=dict),
    Column("status", String, nullable=False, default="new", index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

# Both filtered and unfiltered pages must seek into the campaign in primary-key order.
_cursor_indexes = (
    Index("ix_prospects_campaign_cursor", prospects_table.c.engagement_id, prospects_table.c.id),
    Index("ix_prospects_campaign_status_cursor", prospects_table.c.engagement_id,
          prospects_table.c.status, prospects_table.c.id),
)

accounts_table = Table(
    "accounts",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("engagement_id", String, nullable=False, index=True),
    Column("company_domain", String, nullable=False, index=True),
    Column("company_name", String, nullable=True),
    Column("evidence_json", JSON, nullable=False, default=list),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("tenant_id", "engagement_id", "company_domain", name="uq_account_tenant_eng_domain"),
)


agents_table = Table(
    "agents",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=True, index=True),
    Column("engagement_id", String, nullable=False, index=True),
    Column("runner_kind", String, nullable=False),
    Column("config", JSON, nullable=False, default=dict),
    Column("status", String, nullable=False, default="active"),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


jobs_table = Table(
    "jobs",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=True, index=True),
    Column("engagement_id", String, nullable=False, index=True),
    Column("agent_id", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("payload", JSON, nullable=False, default=dict),
    Column("state", String, nullable=False, default="pending", index=True),
    Column("prospect_id", String, nullable=True),
    Column("parent_job_id", String, nullable=True),
    Column("requires_approval", Boolean, nullable=False, default=False),
    Column("scheduled_for", DateTime(timezone=True), nullable=False),
    Column("not_before", DateTime(timezone=True), nullable=True),
    Column("attempt", Integer, nullable=False, default=0),
    Column("max_attempts", Integer, nullable=False, default=3),
    Column("last_error", Text, nullable=True),
    Column("result", JSON, nullable=False, default=dict),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)


events_table = Table(
    "events",
    metadata,
    Column("id", String, primary_key=True),
    Column("kind", String, nullable=False, index=True),
    Column("engagement_id", String, nullable=True, index=True),
    Column("agent_id", String, nullable=True),
    Column("job_id", String, nullable=True, index=True),
    Column("prospect_id", String, nullable=True, index=True),
    Column("payload", JSON, nullable=False, default=dict),
    Column("occurred_at", DateTime(timezone=True), nullable=False, index=True),
)


cost_entries_table = Table(
    "cost_entries",
    metadata,
    Column("id", String, primary_key=True),
    Column("engagement_id", String, nullable=False, index=True),
    Column("job_id", String, nullable=True),
    Column("category", String, nullable=False, index=True),
    Column("amount_cents", Integer, nullable=False),
    Column("metadata_json", JSON, nullable=False, default=dict),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
)


orphaned_replies_table = Table(
    "orphaned_replies",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=True, index=True),
    Column("from_email", String, nullable=False, index=True),
    Column("from_name", String, nullable=True),
    Column("subject", String, nullable=True),
    Column("snippet", Text, nullable=True),
    Column("external_message_id", String, nullable=True, index=True),
    Column("attached_prospect_id", String, nullable=True),
    Column("status", String, nullable=False, default="unmatched", index=True),
    Column("received_at", DateTime(timezone=True), nullable=False),
)


mailboxes_table = Table(
    "mailboxes",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("user_id", String, nullable=True),
    Column("provider", String, nullable=False, default="gmail"),
    Column("email_address", String, nullable=False, index=True),
    Column("display_name", String, nullable=True),
    # OAuth credentials (stored as JSON authorized-user-info blob)
    Column("credentials_json", JSON, nullable=True),
    Column("oauth_client_id", String, nullable=True),
    Column("oauth_client_secret", String, nullable=True),
    # Rate limits / warmup (M5/M9)
    Column("max_emails_per_day", Integer, nullable=False, default=50),
    Column("emails_sent_today", Integer, nullable=False, default=0),
    Column("last_send_reset", DateTime(timezone=True), nullable=True),
    Column("warmup_day", Integer, nullable=False, default=0),
    # Health
    Column("status", String, nullable=False, default="active", index=True),  # active|paused|revoked|warming
    Column("reputation_score", Integer, nullable=False, default=100),
    Column("last_error", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)


# One owner-approved, fixed internal check per workspace per UTC day. No
# contacts, campaign jobs, message bodies, grants or arbitrary recipients.
mailbox_checks = Table(
    "mailbox_checks", metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False),
    Column("user_id", String, nullable=False),
    Column("day", String, nullable=False),
    Column("sender_id", String, nullable=False),
    Column("recipient_id", String, nullable=False),
    Column("pair_digest", String, nullable=False),
    Column("state", String, nullable=False),
    Column("message_id", String),
    Column("thread_id", String),
    Column("reply_id", String),
    Column("classification", String),
    Column("triage", String),
    Column("draft_ready", Boolean),
    Column("calendar_start", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("tenant_id", "day", name="uq_mailbox_check_day"),
)


def check_scope(tenant_id: str) -> str:
    return "mailbox-check:" + tenant_id


# Provider I/O happens outside the transaction. Outstanding and ambiguous
# requests consume capacity until reconciled. A unique job may never send twice.
delivery_reservations = Table(
    "delivery_reservations", metadata,
    Column("job_id", String, primary_key=True),
    Column("engagement_id", String, nullable=False, index=True),
    Column("mailbox_id", String, index=True),
    Column("outcome", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, index=True),
)


# Keep explicit opt-outs independent of mutable campaign rows and future imports.
suppressions_table = Table(
    "address_suppressions", metadata,
    Column("scope", String, primary_key=True),
    Column("address", String, primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


storage_revisions = Table(
    "storage_revisions", metadata,
    Column("name", String, primary_key=True),
    Column("applied_at", DateTime(timezone=True), nullable=False),
)


def suppression_scope(engagement_id: str, tenant_id: Optional[str]) -> str:
    return "workspace:" + tenant_id if tenant_id else "campaign:" + engagement_id


# The operator's attestation refers to the addresses reviewed at activation.
# It is not evidence that the recipient themselves granted permission.
audience_confirmations = Table(
    "audience_confirmations", metadata,
    Column("engagement_id", String, nullable=False, index=True),
    Column("prospect_id", String, primary_key=True),
    Column("email", String, nullable=False),
    Column("event_id", String, nullable=False),
    Column("confirmed_at", DateTime(timezone=True), nullable=False),
)


cost_holds_table = Table(
    "campaign_cost_holds", metadata,
    Column("key", String, primary_key=True),
    Column("engagement_id", String, nullable=False, index=True),
    Column("estimated_micro_usd", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


def _entry_micro_usd():
    """Use token or provider detail when present. Older entries only stored integer cents."""
    costs = cost_entries_table.c
    raw = costs.metadata_json["cost_micro_usd"].as_string().cast(String)
    # Historical rows may have incomplete metadata. PostgreSQL rejects a direct
    # cast of arbitrary strings, SQLite silently converts many of them to zero.
    precise = case((raw.regexp_match(r"^[0-9]{1,18}$"), raw.cast(BigInteger)))
    return func.coalesce(func.nullif(precise, 0), costs.amount_cents.cast(BigInteger) * 10_000)


def _cents(total_micro_usd: int) -> int:
    return (int(total_micro_usd) + 9999) // 10_000


booking_claims_table = Table(
    "booking_claims", metadata,
    Column("prospect_id", String, primary_key=True),
    Column("reply_id", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

# Mailbox receipt identity is independent of a user-facing reply. A DSN or an
# automatic acknowledgement must also be processed only once.
mail_receipts_table = Table(
    "mail_receipts", metadata,
    Column("id", String, primary_key=True),
    Column("engagement_id", String, nullable=False, index=True),
    Column("mailbox_id", String),
    Column("thread_id", String, nullable=False),
    Column("rfc_message_id", String),
    Column("subject", Text),
    Column("reply_id", String, index=True),
    Column("outcome", String, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

reply_poll_schedule = Table(
    "reply_poll_schedule", metadata,
    Column("mailbox_id", String, primary_key=True),
    Column("campaign_id", String, nullable=False),
    Column("next_due", DateTime(timezone=True), nullable=False),
)


# One opt-in per mailbox. Deletion invalidates outstanding work. Re-enabling
# creates a new generation so delayed jobs cannot reuse an old permission.
reply_monitors = Table(
    "reply_monitors", metadata,
    Column("mailbox_id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("user_id", String, nullable=False),
    Column("generation", String, nullable=False),
    Column("enabled_at", DateTime(timezone=True), nullable=False),
    Column("last_attempt", DateTime(timezone=True)),
    Column("last_success", DateTime(timezone=True)),
    Column("outcome", String, nullable=False, default="waiting"),
    Column("reads", Integer, nullable=False, default=0),
    Column("replies", Integer, nullable=False, default=0),
    Column("proof_check", String),
    Column("proof_state", String, nullable=False, default="none"),
    Column("proof_at", DateTime(timezone=True)),
    Index("ix_reply_monitor_proof", "proof_state", "proof_at"),
)


# One shared, bounded public page history per role. Workspace state holds
# a cursor only. A watch never creates a prospect or activates a campaign.
hiring_channels = Table(
    "hiring_channels", metadata,
    Column("role", String, primary_key=True),
    Column("revision", Integer, nullable=False, default=0),
    Column("floor", Integer, nullable=False, default=0),
    Column("items", JSON, nullable=False, default=list),
    Column("checked", Integer, nullable=False, default=0),
    Column("failed", Integer, nullable=False, default=0),
    Column("due", Integer, nullable=False, default=0),
    Column("lease", String),
)

hiring_watches = Table(
    "hiring_watches", metadata,
    Column("tenant_id", String, primary_key=True),
    Column("role", String, primary_key=True, index=True),
    Column("generation", String, nullable=False),
    Column("reviewed", Integer, nullable=False),
    Column("started", Integer, nullable=False),
)


# A reporting slot is a one-use survey response. Never store addresses,
# message bodies or shared mailbox credentials in the panel.
placement_panels = Table(
    "placement_panels", metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("label", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("closed_at", DateTime(timezone=True)),
    UniqueConstraint("tenant_id", "label"),
)

placement_slots = Table(
    "placement_slots", metadata,
    Column("id", String, primary_key=True),
    Column("panel_id", String, nullable=False, index=True),
    Column("number", Integer, nullable=False),
    Column("provider", String, nullable=False),
    Column("folder", String),
    Column("reported_at", DateTime(timezone=True)),
    UniqueConstraint("panel_id", "number"),
)

pilot_requests = Table(
    "pilot_requests", metadata,
    Column("tenant_id", String, primary_key=True),
    Column("user_id", String, nullable=False),
    Column("offer", String, nullable=False),
    Column("requested_at", DateTime(timezone=True), nullable=False),
)

removal_requests = Table(
    "removal_requests", metadata,
    Column("tenant_id", String, primary_key=True),
    Column("user_id", String, primary_key=True),
    Column("requested_at", DateTime(timezone=True), nullable=False, index=True),
)


replies_table = Table(
    "replies",
    metadata,
    Column("id", String, primary_key=True),
    Column("engagement_id", String, nullable=False, index=True),
    Column("prospect_id", String, nullable=False, index=True),
    Column("job_id", String, nullable=True),
    Column("snippet", Text, nullable=False),
    Column("classification", String, nullable=False, default="objection"),
    Column("suggested_reply", Text, nullable=False, default=""),
    Column("status", String, nullable=False, default="pending", index=True),
    Column("received_at", DateTime(timezone=True), nullable=False),
    Column("external_message_id", String, nullable=True, index=True),
)

# Avoid rereading every reply in a campaign for each historical contact on upgrade.
_reply_lookup_index = Index("ix_replies_campaign_prospect", replies_table.c.engagement_id, replies_table.c.prospect_id)


meetings_table = Table(
    "meetings",
    metadata,
    Column("id", String, primary_key=True),
    Column("engagement_id", String, nullable=False, index=True),
    Column("prospect_id", String, nullable=False, index=True),
    Column("reply_id", String, nullable=True),
    Column("scheduled_for", DateTime(timezone=True), nullable=False),
    Column("status", String, nullable=False, default="booked", index=True),
    Column("booked_at", DateTime(timezone=True), nullable=False),
    Column("notes", Text, nullable=False, default=""),
)


# ── Signal Intelligence (Attainly Signal Platform) ─────────────────────────────

signal_sources_table = Table(
    "signal_sources",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("connector_kind", String, nullable=False),
    Column("name", String, nullable=False),
    Column("config_json", JSON, nullable=False, default=dict),
    Column("enabled", Boolean, nullable=False, default=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

signal_events_table = Table(
    "signal_events",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("source_id", String, nullable=False, index=True),
    Column("source_event_id", String, nullable=False),
    Column("signal_type", String, nullable=False, index=True),
    Column("entity_type", String, nullable=False, default="company"),
    Column("entity_id", String, nullable=True),
    Column("company_domain", String, nullable=False, index=True),
    Column("company_name", String, nullable=True),
    Column("person_identifier", String, nullable=True),
    Column("occurred_at", DateTime(timezone=True), nullable=False, index=True),
    Column("observed_at", DateTime(timezone=True), nullable=False),
    Column("confidence", String, nullable=False, default="0.85"),
    Column("evidence_json", JSON, nullable=False, default=dict),
    Column("source_url", String, nullable=True),
    Column("raw_payload_json", JSON, nullable=False, default=dict),
    Column("metadata_json", JSON, nullable=False, default=dict),
    Column("trace_id", String, nullable=True, index=True),
    Column("schema_version", String, nullable=False, default="1.0.0"),
    Column("freshness", String, nullable=False, default="manual"),
    Column("canonical_signal_id", String, nullable=True, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

canonical_signals_table = Table(
    "canonical_signals",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("signal_type", String, nullable=False, index=True),
    Column("company_domain", String, nullable=False, index=True),
    Column("entity_type", String, nullable=False, default="company"),
    Column("entity_id", String, nullable=True),
    Column("company_name", String, nullable=True),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("confidence", String, nullable=False, default="0.85"),
    Column("evidence_json", JSON, nullable=False, default=dict),
    Column("source_count", Integer, nullable=False, default=1),
    Column("source_event_ids_json", JSON, nullable=False, default=list),
    Column("first_observed_at", DateTime(timezone=True), nullable=False),
    Column("last_observed_at", DateTime(timezone=True), nullable=False, index=True),
    Column("metadata_json", JSON, nullable=False, default=dict),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

signal_connector_state_table = Table(
    "signal_connector_state",
    metadata,
    Column("source_id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("last_cursor", String, nullable=True),
    Column("last_success_at", DateTime(timezone=True), nullable=True),
    Column("last_event_at", DateTime(timezone=True), nullable=True),
    Column("error_state", Text, nullable=True),
    Column("retry_count", Integer, nullable=False, default=0),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

signal_ingestion_runs_table = Table(
    "signal_ingestion_runs",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("source_id", String, nullable=False, index=True),
    Column("connector_kind", String, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True), nullable=False),
    Column("events_seen", Integer, nullable=False, default=0),
    Column("events_created", Integer, nullable=False, default=0),
    Column("events_deduped", Integer, nullable=False, default=0),
    Column("signals_rejected", Integer, nullable=False, default=0),
    Column("prospects_created", Integer, nullable=False, default=0),
    Column("duration_ms", Integer, nullable=False, default=0),
    Column("error_state", Text, nullable=True),
    Column("trace_id", String, nullable=True, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

mcp_audit_events_table = Table(
    "mcp_audit_events",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("actor", String, nullable=False),
    Column("tool_name", String, nullable=False, index=True),
    Column("arguments_hash", String, nullable=False),
    Column("arguments_safe", Text, nullable=False),
    Column("result_status", String, nullable=False),
    Column("trace_id", String, nullable=True),
    Column("error", Text, nullable=True),
    Column("occurred_at", DateTime(timezone=True), nullable=False, index=True),
)

signal_webhook_replays_table = Table(
    "signal_webhook_replays",
    metadata,
    Column("id", String, primary_key=True),
    Column("tenant_id", String, nullable=False, index=True),
    Column("source_id", String, nullable=False, index=True),
    Column("replay_key", String, nullable=False),
    Column("nonce", String, nullable=True),
    Column("body_hash", String, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False, index=True),
    UniqueConstraint("tenant_id", "source_id", "replay_key", name="uq_webhook_replay_key"),
    UniqueConstraint("tenant_id", "source_id", "nonce", name="uq_webhook_nonce"),
)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """SQLite drops tzinfo; reattach UTC for consistency with type contracts."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _coerce_json(value: Any) -> dict:
    """Tolerate strings if a column was previously stored as TEXT."""
    if value is None:
        return {}
    if isinstance(value, str):
        try:
            return _json.loads(value)
        except _json.JSONDecodeError:
            return {}
    return dict(value)


def _row_to_engagement(row: Any) -> Engagement:
    return Engagement(
        id=row.id,
        customer_name=row.customer_name,
        offer=row.offer,
        icp_description=row.icp_description,
        icp_filters=_coerce_json(row.icp_filters),
        booking_url=row.booking_url,
        monthly_meeting_target=row.monthly_meeting_target,
        price_per_outcome_cents=row.price_per_outcome_cents,
        monthly_budget_cents=row.monthly_budget_cents,
        status=row.status,
        created_at=_ensure_utc(row.created_at),  # type: ignore[arg-type]
        metadata=_coerce_json(row.metadata_json),
    )


def _row_to_prospect(row: Any) -> Prospect:
    return Prospect(
        id=row.id,
        engagement_id=row.engagement_id,
        email=row.email,
        full_name=row.full_name,
        company=row.company,
        title=row.title,
        raw=_coerce_json(row.raw),
        research=_coerce_json(row.research),
        status=row.status,
        created_at=_ensure_utc(row.created_at),  # type: ignore[arg-type]
    )


def _row_to_account(row: Any):
    from engine.core.types import Account

    return Account(
        id=row.id,
        tenant_id=row.tenant_id,
        engagement_id=row.engagement_id,
        company_domain=row.company_domain,
        company_name=row.company_name,
        evidence=list(_coerce_json(row.evidence_json) or []),
        created_at=_ensure_utc(row.created_at),
        updated_at=_ensure_utc(row.updated_at),
    )


def _row_to_agent(row: Any) -> Agent:
    return Agent(
        id=row.id,
        engagement_id=row.engagement_id,
        runner_kind=row.runner_kind,
        config=_coerce_json(row.config),
        status=row.status,
        created_at=_ensure_utc(row.created_at),  # type: ignore[arg-type]
    )


def _row_to_job(row: Any) -> Job:
    return Job(
        id=row.id,
        engagement_id=row.engagement_id,
        agent_id=row.agent_id,
        kind=JobKind(row.kind),
        payload=_coerce_json(row.payload),
        state=row.state,
        prospect_id=row.prospect_id,
        parent_job_id=row.parent_job_id,
        requires_approval=bool(row.requires_approval),
        scheduled_for=_ensure_utc(row.scheduled_for),  # type: ignore[arg-type]
        not_before=_ensure_utc(row.not_before),
        attempt=row.attempt,
        max_attempts=row.max_attempts,
        last_error=row.last_error,
        result=_coerce_json(row.result),
        created_at=_ensure_utc(row.created_at),  # type: ignore[arg-type]
        updated_at=_ensure_utc(row.updated_at),  # type: ignore[arg-type]
    )


def _row_to_event(row: Any) -> Event:
    return Event(
        id=row.id,
        kind=EventKind(row.kind),
        engagement_id=row.engagement_id,
        agent_id=row.agent_id,
        job_id=row.job_id,
        prospect_id=row.prospect_id,
        payload=_coerce_json(row.payload),
        occurred_at=_ensure_utc(row.occurred_at),  # type: ignore[arg-type]
    )


def _row_to_cost(row: Any) -> CostEntry:
    return CostEntry(
        id=row.id,
        engagement_id=row.engagement_id,
        job_id=row.job_id,
        category=row.category,
        amount_cents=row.amount_cents,
        metadata=_coerce_json(row.metadata_json),
        occurred_at=_ensure_utc(row.occurred_at),  # type: ignore[arg-type]
    )


def _row_to_reply(row: Any) -> Reply:
    return Reply(
        id=row.id,
        engagement_id=row.engagement_id,
        prospect_id=row.prospect_id,
        job_id=row.job_id,
        snippet=row.snippet,
        classification=row.classification,
        suggested_reply=row.suggested_reply,
        status=row.status,
        received_at=_ensure_utc(row.received_at),  # type: ignore[arg-type]
        external_message_id=row.external_message_id,
    )


def _row_to_meeting(row: Any) -> Meeting:
    return Meeting(
        id=row.id,
        engagement_id=row.engagement_id,
        prospect_id=row.prospect_id,
        reply_id=row.reply_id,
        scheduled_for=_ensure_utc(row.scheduled_for),  # type: ignore[arg-type]
        status=row.status,
        booked_at=_ensure_utc(row.booked_at),  # type: ignore[arg-type]
        notes=row.notes,
    )


def _row_to_tenant(row: Any) -> Tenant:
    return Tenant(
        id=row.id,
        name=row.name,
        plan=row.plan,
        trial_ends_at=_ensure_utc(row.trial_ends_at) if getattr(row, "trial_ends_at", None) else None,
        created_at=_ensure_utc(row.created_at),  # type: ignore[arg-type]
        updated_at=_ensure_utc(row.updated_at),  # type: ignore[arg-type]
    )


def _row_to_user(row: Any) -> User:
    return User(
        id=row.id,
        tenant_id=row.tenant_id,
        email=row.email,
        password_hash=row.password_hash,
        full_name=row.full_name or "",
        role=row.role,
        is_active=bool(row.is_active),
        created_at=_ensure_utc(row.created_at),  # type: ignore[arg-type]
        updated_at=_ensure_utc(row.updated_at),  # type: ignore[arg-type]
    )


def _row_to_mailbox(row: Any) -> "Mailbox":
    from engine.auth.mailbox_models import Mailbox
    return Mailbox(
        id=row.id,
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        provider=row.provider,
        email_address=row.email_address,
        display_name=row.display_name,
        credentials_json=decrypt_json_blob(_coerce_json(row.credentials_json)) if row.credentials_json else None,
        oauth_client_id=row.oauth_client_id,
        oauth_client_secret=decrypt_text(row.oauth_client_secret),
        max_emails_per_day=row.max_emails_per_day,
        emails_sent_today=row.emails_sent_today,
        last_send_reset=_ensure_utc(row.last_send_reset),
        warmup_day=row.warmup_day,
        status=row.status,
        reputation_score=row.reputation_score,
        last_error=row.last_error,
        created_at=_ensure_utc(row.created_at),  # type: ignore[arg-type]
        updated_at=_ensure_utc(row.updated_at),  # type: ignore[arg-type]
    )


# ─────────────────────────────────────────────────────────────────────────────
# Connection management
# ─────────────────────────────────────────────────────────────────────────────


class _EngineHolder:
    """
    Wraps a SQLAlchemy Engine so the three storage classes can share it.

    Each operation opens a transactional connection (`begin()`); we don't
    keep long-lived connections around. Concurrency safety comes from
    SQLite's WAL mode + serialized writes, or from Postgres natively
    once we migrate.
    """

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @contextmanager
    def conn(self) -> Iterator[Connection]:
        with self.engine.begin() as connection:
            yield connection


def _migrate_add_columns(conn: Connection) -> None:
    """Upgrade old tables on the same connection that holds the startup lock."""
    from sqlalchemy import inspect
    from sqlalchemy.schema import CreateIndex

    inspector = inspect(conn)
    if "trial_ends_at" not in {c["name"] for c in inspector.get_columns("tenants")}:
        conn.exec_driver_sql("ALTER TABLE tenants ADD COLUMN trial_ends_at TIMESTAMP")

    # create_all skips indexes on existing tables.
    for index in (*_cursor_indexes, _reply_lookup_index):
        if not inspector.has_index(index.table.name, index.name):
            conn.execute(CreateIndex(index, if_not_exists=True))

    if "tenant_id" not in {c["name"] for c in inspector.get_columns("signal_connector_state")}:
        conn.exec_driver_sql("ALTER TABLE signal_connector_state ADD COLUMN tenant_id VARCHAR")


def _recover_historical_opt_outs(c: Connection) -> None:
    """Populate the durable workspace list once, including stops mislabelled without a model.

    Store the time we discovered the suppression. Leave the original reply, label
    and timeline intact. The revision and every write commit or roll back together.
    """
    revision = "workspace-opt-outs-v1"
    p, r, e, s = prospects_table.c, replies_table.c, engagements_table.c, suppressions_table.c
    now = datetime.now(timezone.utc)
    if c.scalar(select(storage_revisions.c.name).where(storage_revisions.c.name == revision)):
        return
    insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
    claim = insert(storage_revisions).values(name=revision, applied_at=now).on_conflict_do_nothing()
    if not c.scalar(claim.returning(storage_revisions.c.name)):
        return
    owner = prospects_table.join(engagements_table, p.engagement_id == e.id)
    scope = case((e.tenant_id.is_not(None), literal("workspace:") + e.tenant_id),
                 else_=literal("campaign:") + e.id)
    address = func.lower(func.trim(p.email))
    usable = func.nullif(address, "").is_not(None)
    historical = select(scope, address, literal(now)).select_from(owner).where(
        usable, p.status == "unsubscribed",
    )
    c.execute(insert(suppressions_table).from_select(
        ["scope", "address", "created_at"], historical,
    ).on_conflict_do_nothing())
    # No network or model. Read only the old reply fields needed for the decision.
    linked = owner.join(replies_table, (r.engagement_id == p.engagement_id) & (r.prospect_id == p.id))
    messages = select(scope, address, r.classification, r.snippet).select_from(linked).where(
        usable, p.status != "unsubscribed",
    )
    with c.execute(messages.execution_options(yield_per=500)) as rows:
        for batch in rows.partitions(500):
            from engine.services.inbound import explicit_opt_out
            recovered = [
                {"scope": target, "address": email, "created_at": now}
                for target, email, label, snippet in batch
                if label in {"unsubscribe", "do_not_contact"} or explicit_opt_out(snippet)
            ]
            if recovered:
                c.execute(insert(suppressions_table).on_conflict_do_nothing(), recovered)
    # A second campaign may already have a draft for this address. Materialize
    # the hold on all matching contacts so list views, dispatch and exports agree.
    known = select(s.address).select_from(
        engagements_table.join(suppressions_table, s.scope == scope),
    ).where(e.id == p.engagement_id, s.address == address).correlate(prospects_table)
    c.execute(prospects_table.update().where(
        p.status.in_(("new", "sent", "contacted", "replied", "delivery_review")), known.exists(),
    ).values(status="unsubscribed"))


def open_storage(url: str = "sqlite:///autoreach_engine.db") -> tuple[
    "SqliteStore",
    "SqliteEventSink",
    "SqliteCostLedger",
]:
    """
    Open a SQLite or Postgres URL and return the three storage backends
    sharing one Engine.

    Postgres
    --------
    * `postgres://` is rewritten to `postgresql://` (Render/Heroku quirk;
      SQLAlchemy 2.x requires the latter).
    * Connection pooling is enabled (pool_pre_ping handles stale connections).

    SQLite
    ------
    * WAL mode for safer concurrent reads.
    * Same Table definitions — zero schema changes between the two.
    """
    # Normalize the Render/Heroku-style postgres scheme.
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)

    # Azure/prod secrets may use postgresql+psycopg:// (v3). Prefer the
    # driver that is actually installed so a missing optional package does
    # not crash-loop the web tier.
    if url.startswith("postgresql+") or url.startswith("postgresql://"):
        try:
            import psycopg  # noqa: F401
            if url.startswith("postgresql://"):
                url = "postgresql+psycopg://" + url[len("postgresql://") :]
        except ImportError:
            if "+psycopg://" in url and "+psycopg2://" not in url:
                url = url.replace("postgresql+psycopg://", "postgresql+psycopg2://", 1)

    is_sqlite = url.startswith("sqlite")

    if is_sqlite:
        engine = create_engine(
            url,
            future=True,
            connect_args={"check_same_thread": False},
        )
    else:
        # Two connections per process, no burst pools. At 3 x 2 web workers
        # and 2 x 2 Celery children, steady-state demand is bounded at 20.
        engine = create_engine(
            url,
            future=True,
            pool_size=2,
            max_overflow=0,
            pool_timeout=5,
            pool_recycle=300,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 5},
        )

    try:
        with engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                # Serialize concurrent Gunicorn/Celery cold starts. This
                # transaction owns the lock, DDL and one-time data recovery.
                conn.exec_driver_sql("SELECT pg_advisory_xact_lock(1749152046, 1)")
            metadata.create_all(conn)
            _migrate_add_columns(conn)
            _recover_historical_opt_outs(conn)
        if is_sqlite:
            with engine.begin() as conn:
                conn.exec_driver_sql("PRAGMA journal_mode=WAL")
                conn.exec_driver_sql("PRAGMA synchronous=NORMAL")
    except BaseException:
        engine.dispose()
        raise
    holder = _EngineHolder(engine)
    return (
        SqliteStore(holder),
        SqliteEventSink(holder),
        SqliteCostLedger(holder),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Store
# ─────────────────────────────────────────────────────────────────────────────


def monitored_receipt():
    """Same eligibility rule in the owner count, the scheduler and the thread reader."""
    e, p = events_table.c, prospects_table.c
    return ((e.kind == EventKind.EMAIL_SENT.value) & (e.payload["gmail_message_id"].as_string() != "")
            & (e.payload["gmail_thread_id"].as_string() != "")
            & p.status.in_(("new", "sent", "contacted", "replied")) & (p.email != ""))


class ProspectLimitExceeded(ValueError):
    """Adding the net-new contacts in an import would exceed the plan."""


class SqliteStore:
    """Concrete `engine.core.protocols.Store` backed by SQLite/Postgres."""

    def __init__(self, holder: _EngineHolder) -> None:
        self._holder = holder

    @contextmanager
    def _campaign_write(self, engagement_id: str) -> Iterator[tuple[Connection, Optional[str]]]:
        """Serialize check + insert across processes, including on existing databases."""
        with self._holder.conn() as c:
            if c.dialect.name == "sqlite" and not c.connection.driver_connection.in_transaction:
                # The sqlite3 legacy transaction mode doesn't lock on a SELECT.
                c.exec_driver_sql("BEGIN IMMEDIATE")
            tenant_id = c.scalar(
                select(engagements_table.c.tenant_id)
                .where(engagements_table.c.id == engagement_id)
                .with_for_update()
            )
            if tenant_id:
                c.execute(select(tenants_table.c.id).where(tenants_table.c.id == tenant_id).with_for_update())
            yield c, tenant_id

    # ── Tenants (M1) ──────────────────────────────────────────────────────

    def save_tenant(self, tenant: Tenant) -> None:
        values = {
            "id": tenant.id, "name": tenant.name, "plan": tenant.plan,
            "trial_ends_at": tenant.trial_ends_at,
            "created_at": tenant.created_at, "updated_at": tenant.updated_at,
        }
        with self._holder.conn() as c:
            existing = c.execute(select(tenants_table.c.id).where(tenants_table.c.id == tenant.id)).first()
            if existing:
                c.execute(tenants_table.update().where(tenants_table.c.id == tenant.id).values(**values))
            else:
                c.execute(tenants_table.insert().values(**values))

    def get_tenant(self, tenant_id: str) -> Optional[Tenant]:
        with self._holder.conn() as c:
            row = c.execute(select(tenants_table).where(tenants_table.c.id == tenant_id)).first()
            return _row_to_tenant(row) if row else None

    # ── Users (M1) ────────────────────────────────────────────────────────

    def save_user(self, user: User) -> None:
        values = {
            "id": user.id, "tenant_id": user.tenant_id, "email": user.email,
            "password_hash": user.password_hash, "full_name": user.full_name,
            "role": user.role, "is_active": user.is_active,
            "created_at": user.created_at, "updated_at": user.updated_at,
        }
        with self._holder.conn() as c:
            existing = c.execute(select(users_table.c.id).where(users_table.c.id == user.id)).first()
            if existing:
                c.execute(users_table.update().where(users_table.c.id == user.id).values(**values))
            else:
                c.execute(users_table.insert().values(**values))

    def get_user(self, user_id: str) -> Optional[User]:
        with self._holder.conn() as c:
            row = c.execute(select(users_table).where(users_table.c.id == user_id)).first()
            return _row_to_user(row) if row else None

    def get_user_by_email(self, email: str) -> Optional[User]:
        with self._holder.conn() as c:
            row = c.execute(select(users_table).where(users_table.c.email == email.lower())).first()
            return _row_to_user(row) if row else None

    def list_users_for_tenant(self, tenant_id: str) -> Iterable[User]:
        with self._holder.conn() as c:
            rows = c.execute(select(users_table).where(users_table.c.tenant_id == tenant_id)).all()
            return [_row_to_user(r) for r in rows]

    # ── Mailboxes (M4) ────────────────────────────────────────────────────

    def save_mailbox(self, mailbox) -> None:
        values = {
            "id": mailbox.id, "tenant_id": mailbox.tenant_id, "user_id": mailbox.user_id,
            "provider": mailbox.provider, "email_address": mailbox.email_address,
            "display_name": mailbox.display_name,
            "credentials_json": encrypt_json_blob(dict(mailbox.credentials_json)) if mailbox.credentials_json else None,
            "oauth_client_id": mailbox.oauth_client_id,
            "oauth_client_secret": encrypt_text(mailbox.oauth_client_secret),
            "max_emails_per_day": mailbox.max_emails_per_day,
            "emails_sent_today": mailbox.emails_sent_today,
            "last_send_reset": mailbox.last_send_reset,
            "warmup_day": mailbox.warmup_day, "status": mailbox.status,
            "reputation_score": mailbox.reputation_score, "last_error": mailbox.last_error,
            "created_at": mailbox.created_at, "updated_at": mailbox.updated_at,
        }
        with self._holder.conn() as c:
            existing = c.execute(select(mailboxes_table.c.id).where(mailboxes_table.c.id == mailbox.id)).first()
            if existing:
                c.execute(mailboxes_table.update().where(mailboxes_table.c.id == mailbox.id).values(**values))
            else:
                c.execute(mailboxes_table.insert().values(**values))

    def get_mailbox(self, mailbox_id: str):
        with self._holder.conn() as c:
            row = c.execute(select(mailboxes_table).where(mailboxes_table.c.id == mailbox_id)).first()
            return _row_to_mailbox(row) if row else None

    def list_mailboxes(self, tenant_id: str, *, status: Optional[str] = None):
        stmt = select(mailboxes_table).where(mailboxes_table.c.tenant_id == tenant_id)
        if status is not None:
            stmt = stmt.where(mailboxes_table.c.status == status)
        with self._holder.conn() as c:
            return [_row_to_mailbox(r) for r in c.execute(stmt).all()]

    def list_all_mailboxes(self, *, status: Optional[str] = None):
        stmt = select(mailboxes_table)
        if status is not None:
            stmt = stmt.where(mailboxes_table.c.status == status)
        with self._holder.conn() as c:
            return [_row_to_mailbox(r) for r in c.execute(stmt).all()]

    def renew_gmail(self, mailbox, *, user_id: str, credentials_json: dict,
                    client_id: str, client_secret: str) -> bool:
        """Refresh a connection without changing its address, volume counters or pause state."""
        from uuid import uuid4
        m = mailboxes_table.c
        with self._holder.conn() as c:
            renewed = c.execute(mailboxes_table.update().where(
                m.id == mailbox.id, m.tenant_id == mailbox.tenant_id, m.provider == "gmail",
                m.email_address == mailbox.email_address, m.status != "revoked",
                (m.user_id == user_id) | m.user_id.is_(None),
            ).values(
                user_id=user_id, credentials_json=encrypt_json_blob(dict(credentials_json)),
                oauth_client_id=client_id, oauth_client_secret=encrypt_text(client_secret),
                last_error=case((m.status == "paused", m.last_error), else_=None),
                updated_at=datetime.now(timezone.utc),
            )).rowcount == 1
            if renewed:
                # Consent follows the same account. A previous diagnostic and queued tasks do not.
                t = reply_monitors.c
                c.execute(reply_monitors.update().where(t.mailbox_id == mailbox.id,
                    t.tenant_id == mailbox.tenant_id, t.user_id == user_id).values(
                    generation=uuid4().hex, last_attempt=None, last_success=None, outcome="waiting",
                    reads=0, replies=0, proof_state="none", proof_check=None, proof_at=None,
                ))
            return renewed

    def update_mailbox_credentials(self, mailbox_id: str, *, credentials_json: dict) -> None:
        with self._holder.conn() as c:
            c.execute(mailboxes_table.update().where(mailboxes_table.c.id == mailbox_id).values(
                credentials_json=encrypt_json_blob(dict(credentials_json)),
                updated_at=datetime.now(timezone.utc),
            ))

    def finish_gmail_refresh(self, original, *, credentials_json=None, error=None, revoke=False) -> bool:
        """A slow access refresh must never replace or revoke a newer offline grant."""
        m = mailboxes_table.c
        with self._holder.conn() as c:
            if c.dialect.name == "sqlite" and not c.connection.driver_connection.in_transaction:
                c.exec_driver_sql("BEGIN IMMEDIATE")
            row = c.execute(select(mailboxes_table).where(
                m.id == original.id, m.tenant_id == original.tenant_id, m.provider == "gmail", m.status != "revoked",
            ).with_for_update()).first()
            if not row:
                return False
            latest = _row_to_mailbox(row)
            if latest.oauth_client_id != original.oauth_client_id or latest.credentials_json != original.credentials_json:
                return False
            values = dict(updated_at=datetime.now(timezone.utc))
            if credentials_json is not None:
                values["credentials_json"] = encrypt_json_blob(dict(credentials_json))
            if error is not None:
                values["last_error"] = error[:500]
            if revoke:
                values["status"] = "revoked"
                c.execute(reply_monitors.delete().where(reply_monitors.c.mailbox_id == original.id))
            c.execute(mailboxes_table.update().where(m.id == original.id).values(**values))
            return True

    def disconnect_mailbox(self, mailbox_id, tenant_id):
        """One explicit disconnection removes locally stored access and monitoring together."""
        m = mailboxes_table.c
        with self._holder.conn() as c:
            removed = c.execute(mailboxes_table.update().where(
                m.id == mailbox_id, m.tenant_id == tenant_id,
            ).values(status="revoked", credentials_json=None, oauth_client_id=None, oauth_client_secret=None,
                     updated_at=datetime.now(timezone.utc), last_error="disconnected by user")).rowcount
            if removed:
                c.execute(reply_monitors.delete().where(reply_monitors.c.mailbox_id == mailbox_id,
                                                        reply_monitors.c.tenant_id == tenant_id))
            return removed == 1

    def update_mailbox_status(self, mailbox_id: str, *, status: str, last_error: Optional[str] = None) -> None:
        vals = {"status": status, "updated_at": datetime.now(timezone.utc)}
        if last_error is not None:
            vals["last_error"] = last_error
        with self._holder.conn() as c:
            c.execute(mailboxes_table.update().where(mailboxes_table.c.id == mailbox_id).values(**vals))
            if status in {"paused", "revoked"}:
                c.execute(reply_monitors.delete().where(reply_monitors.c.mailbox_id == mailbox_id))

    @staticmethod
    def _deliveries(c: Connection, campaigns, now: datetime) -> int:
        """Count send events plus reservations without those events, in the same snapshot."""
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        r, e = delivery_reservations.c, events_table.c
        events = select(e.id).where(
            e.engagement_id.in_(campaigns), e.kind == EventKind.EMAIL_SENT.value, e.occurred_at >= midnight,
        )
        pending = select(r.job_id).where(
            r.engagement_id.in_(campaigns), r.created_at >= midnight,
            ~select(e.id).where(e.job_id == r.job_id, e.kind == EventKind.EMAIL_SENT.value).exists(),
        )
        return int(c.scalar(select(func.count()).select_from(events.union_all(pending).subquery())))

    def delivery_count(self, engagement_id: str, now: datetime) -> int:
        with self._holder.conn() as c:
            return self._deliveries(c, [engagement_id], now)

    @classmethod
    def _workspace_limit_reached(cls, c, tenant_id: str, now: datetime) -> bool:
        tenant = c.execute(select(tenants_table.c.plan, tenants_table.c.trial_ends_at)
                           .where(tenants_table.c.id == tenant_id)).first()
        scopes = select(engagements_table.c.id).where(
            engagements_table.c.tenant_id == tenant_id,
        ).union_all(select(literal(check_scope(tenant_id))))
        return cls._deliveries(c, scopes, now) >= get_plan_limits(effective_plan(tenant, now=now)).max_emails_per_day

    @staticmethod
    def _take_mailbox_slot(c, mb, now: datetime) -> bool:
        from engine.services.mailbox_health import effective_daily_cap
        last = _ensure_utc(mb.last_send_reset or mb.created_at)
        count = mb.emails_sent_today if last.date() == now.date() else 0
        if count >= effective_daily_cap(mb):
            return False
        c.execute(mailboxes_table.update().where(mailboxes_table.c.id == mb.id).values(
            emails_sent_today=count + 1, last_send_reset=now, updated_at=now,
        ))
        return True

    def reserve_delivery(
        self, job_id: str, engagement_id: str, mailbox_id: Optional[str], *,
        outbound_to: Optional[str] = None, prospect_id: Optional[str] = None,
    ):
        """Serialize quota checks across processes. Never hold locks while contacting a provider."""
        from engine.policies.rate_limiter import RateLimitDecision, evaluate_send_policy

        with self._campaign_write(engagement_id) as (c, tenant_id):
            now = datetime.now(timezone.utc)
            eng = c.execute(select(engagements_table).where(engagements_table.c.id == engagement_id)).first()
            if eng is None or eng.status != "active":
                return RateLimitDecision(False, "Campaign is not active.")
            if outbound_to is not None and tenant_id:
                a, p = audience_confirmations.c, prospects_table.c
                address = outbound_to.strip().lower()
                permitted = c.scalar(select(a.prospect_id).join(
                    prospects_table, p.id == a.prospect_id,
                ).where(
                    a.engagement_id == engagement_id, a.prospect_id == prospect_id, a.email == address,
                    p.engagement_id == engagement_id, func.lower(func.trim(p.email)) == address,
                    p.status.in_(("new", "contacted", "sent")),
                ))
                if not permitted:
                    return RateLimitDecision(False, "Confirm permission for this contact before sending.")
                check = (eng.metadata_json or {}).get("deliverability_preflight") or {}
                if not mailbox_id or not check.get("domain") or check.get("is_safe_to_send") is not True:
                    return RateLimitDecision(False, "Connect Gmail and check the sending domain before sending.")
                if not eng.monthly_budget_cents or eng.monthly_budget_cents < 0:
                    return RateLimitDecision(False, "Set a positive monthly budget before sending.")
            reservation = delivery_reservations.c
            if c.scalar(select(reservation.job_id).where(reservation.job_id == job_id)):
                return RateLimitDecision(False, "This delivery already has a reservation. Review delivery history.")
            decision = evaluate_send_policy(eng.metadata_json or {}, self._deliveries(c, [engagement_id], now), now)
            if not decision.allowed:
                return decision
            if tenant_id and self._workspace_limit_reached(c, tenant_id, now):
                return RateLimitDecision(False, "Workspace daily send cap reached.")
            if eng.monthly_budget_cents is not None:
                # Each Gmail acceptance has a one-cent internal cost allocation.
                # Count requests that have not yet produced a ledger debit too.
                spent = self._budget_used_micro_usd(c, engagement_id, now)
                if spent + 10_000 > eng.monthly_budget_cents * 10_000:
                    return RateLimitDecision(False, "Monthly campaign budget exhausted.")
            if prospect_id:
                prospect = c.execute(select(prospects_table.c.status, prospects_table.c.email).where(
                    prospects_table.c.id == prospect_id, prospects_table.c.engagement_id == engagement_id,
                ).with_for_update()).first()
                if (not prospect or not prospect.email or prospect.status in {"unsubscribed", "dead", "bounced", "delivery_review"}
                        or c.scalar(select(suppressions_table.c.address).where(
                            suppressions_table.c.scope == suppression_scope(engagement_id, tenant_id),
                            suppressions_table.c.address == prospect.email.strip().lower(),
                        ))):
                    return RateLimitDecision(False, "Recipient is no longer eligible.")
            if mailbox_id:
                m = mailboxes_table.c
                mb = c.execute(select(m.id, m.status, m.tenant_id, m.provider, m.email_address, m.max_emails_per_day, m.warmup_day,
                                      m.emails_sent_today, m.last_send_reset, m.created_at)
                               .where(m.id == mailbox_id).with_for_update()).first()
                if not mb or mb.tenant_id != tenant_id or mb.status not in {"active", "warming"} or mb.provider != "gmail":
                    return RateLimitDecision(False, "Active Gmail mailbox required.")
                check = (eng.metadata_json or {}).get("deliverability_preflight") or {}
                if check and (check.get("is_safe_to_send") is not True
                              or mb.email_address.rpartition("@")[2].lower() != str(check.get("domain") or "").lower()):
                    return RateLimitDecision(False, "Sending domain has not passed the campaign checks.")
                if not self._take_mailbox_slot(c, mb, now):
                    return RateLimitDecision(False, "Mailbox daily send cap reached.")
            c.execute(delivery_reservations.insert().values(
                job_id=job_id, engagement_id=engagement_id, mailbox_id=mailbox_id, outcome="running", created_at=now,
            ))
            return decision

    @staticmethod
    def _budget_used_micro_usd(c: Connection, engagement_id: str, now: datetime) -> int:
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        costs, reservations = cost_entries_table.c, delivery_reservations.c
        spent = select(func.coalesce(func.sum(_entry_micro_usd()), 0)).where(
            costs.engagement_id == engagement_id, costs.occurred_at >= start,
        ).scalar_subquery()
        pending = select(func.count()).select_from(delivery_reservations).where(
            reservations.engagement_id == engagement_id, reservations.created_at >= start,
            ~select(costs.id).where(costs.job_id == reservations.job_id, costs.category == "email_send").exists(),
        ).scalar_subquery()
        h = cost_holds_table.c
        holds = select(func.coalesce(func.sum(h.estimated_micro_usd), 0)).where(
            h.engagement_id == engagement_id, h.created_at >= start,
        ).scalar_subquery()
        return int(c.scalar(select(spent + pending * 10_000 + holds)))

    def hold_cost(self, engagement_id: str, key: str, *, estimated_micro_usd: int = 10_000) -> bool:
        """Reserve an estimate before paid work. Repeated work with the same key cannot double-charge."""
        if estimated_micro_usd <= 0:
            raise ValueError("Paid work requires a positive cost estimate.")
        with self._campaign_write(engagement_id) as (c, _):
            now = datetime.now(timezone.utc)
            row = c.execute(select(engagements_table.c.monthly_budget_cents).where(
                engagements_table.c.id == engagement_id,
            )).first()
            if row is None:
                return False
            if row.monthly_budget_cents is not None:
                spent = self._budget_used_micro_usd(c, engagement_id, now)
                if spent + estimated_micro_usd > row.monthly_budget_cents * 10_000:
                    return False
            if c.scalar(select(cost_entries_table.c.id).where(cost_entries_table.c.id == key)):
                return False
            insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
            stmt = insert(cost_holds_table).values(
                key=key, engagement_id=engagement_id, estimated_micro_usd=estimated_micro_usd, created_at=now,
            ).on_conflict_do_nothing(index_elements=["key"])
            return c.scalar(stmt.returning(cost_holds_table.c.key)) is not None

    def release_cost(self, key: str) -> None:
        with self._holder.conn() as c:
            c.execute(cost_holds_table.delete().where(cost_holds_table.c.key == key))

    def finish_delivery(self, job_id: str, *, outcome: str) -> None:
        """Release capacity only on a confirmed failure or preview. Unknown is never safe to retry."""
        if outcome not in {"accepted", "unknown", "failed"}:
            raise ValueError("Invalid delivery outcome")
        r = delivery_reservations.c
        with self._holder.conn() as c:
            current = (r.job_id == job_id) & (r.outcome == "running")
            if outcome != "failed":
                c.execute(delivery_reservations.update().where(current).values(outcome=outcome))
                return
            held = c.execute(delivery_reservations.delete().where(current).returning(
                r.mailbox_id, r.created_at,
            )).first()
            if held and held.mailbox_id:
                m = mailboxes_table.c
                next_day = _ensure_utc(held.created_at).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
                c.execute(mailboxes_table.update().where(
                    m.id == held.mailbox_id, m.emails_sent_today > 0, m.last_send_reset < next_day,
                ).values(emails_sent_today=m.emails_sent_today - 1))

    def advance_warming_mailbox(self, mailbox_id: str, *, expected_day: int, final_day: int) -> bool:
        """One ramp step per elapsed day, without a stale write of counters or connection state."""
        m = mailboxes_table.c
        now = datetime.now(timezone.utc)
        next_day = expected_day + 1
        stmt = mailboxes_table.update().where(
            m.id == mailbox_id, m.status == "warming", m.warmup_day == expected_day,
            m.created_at <= now - timedelta(days=next_day),
        ).values(warmup_day=next_day, status="active" if next_day >= final_day else "warming",
                 updated_at=now)
        with self._holder.conn() as c:
            return c.scalar(stmt.returning(m.id)) is not None

    def reset_daily_mailbox_counts(self) -> int:
        now = datetime.now(timezone.utc)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        m = mailboxes_table.c
        with self._holder.conn() as c:
            stmt = mailboxes_table.update().where(
                m.emails_sent_today > 0, func.coalesce(m.last_send_reset, m.created_at) < midnight,
            ).values(emails_sent_today=0, last_send_reset=now, updated_at=now)
            return len(c.execute(stmt.returning(m.id)).all())

    def bump_mailbox_send_count(self, mailbox_id: str, *, amount: int = 1) -> None:
        """Atomically increment today's send counter — feeds the daily-cap gate.

        SQL-level increment (not read-modify-write) so concurrent workers can't
        clobber each other's counts and over-send past the mailbox's daily cap.
        """
        with self._holder.conn() as c:
            c.execute(
                mailboxes_table.update()
                .where(mailboxes_table.c.id == mailbox_id)
                .values(
                    emails_sent_today=mailboxes_table.c.emails_sent_today + amount,
                    updated_at=datetime.now(timezone.utc),
                )
            )

    # ── Orphaned replies (M7) ─────────────────────────────────────────────

    def save_orphaned_reply(self, *, id: str, tenant_id: Optional[str], from_email: str,
                            from_name: Optional[str], subject: Optional[str],
                            snippet: Optional[str], external_message_id: Optional[str],
                            status: str = "unmatched") -> None:
        from datetime import datetime as _dt, timezone as _tz
        values = {
            "id": id, "tenant_id": tenant_id, "from_email": from_email,
            "from_name": from_name, "subject": subject, "snippet": snippet,
            "external_message_id": external_message_id, "attached_prospect_id": None,
            "status": status, "received_at": _dt.now(_tz.utc),
        }
        with self._holder.conn() as c:
            existing = c.execute(select(orphaned_replies_table.c.id).where(
                orphaned_replies_table.c.id == id)).first()
            if existing:
                c.execute(orphaned_replies_table.update().where(
                    orphaned_replies_table.c.id == id).values(**values))
            else:
                c.execute(orphaned_replies_table.insert().values(**values))

    def get_orphaned_by_external_id(self, external_message_id: str):
        with self._holder.conn() as c:
            row = c.execute(select(orphaned_replies_table).where(
                orphaned_replies_table.c.external_message_id == external_message_id)).first()
            return dict(row._mapping) if row else None

    def list_orphaned_replies(self, tenant_id: Optional[str] = None, *, status: str = "unmatched", limit: int = 100):
        stmt = select(orphaned_replies_table).where(orphaned_replies_table.c.status == status)
        if tenant_id is not None:
            stmt = stmt.where(orphaned_replies_table.c.tenant_id == tenant_id)
        stmt = stmt.order_by(orphaned_replies_table.c.received_at.desc()).limit(limit)
        with self._holder.conn() as c:
            return [dict(r._mapping) for r in c.execute(stmt).all()]

    def attach_orphaned_reply(self, orphan_id: str, prospect_id: str, *, tenant_id: Optional[str] = None) -> bool:
        """Attach for manual review and stop the prospect sequence in the same transaction.

        The sender may be a colleague. Do not automatically redirect a reply
        to the selected contact, or mark them as the author of an opt-out.
        """
        orphan = orphaned_replies_table.c
        with self._holder.conn() as c:
            conditions = [orphan.id == orphan_id, orphan.status == "unmatched"]
            if tenant_id is not None:
                conditions.append(orphan.tenant_id == tenant_id)
            owned = select(prospects_table.c.id).where(prospects_table.c.id == prospect_id)
            if tenant_id is not None:
                owned = owned.where(prospects_table.c.tenant_id == tenant_id)
            stmt = orphaned_replies_table.update().where(*conditions, owned.exists()).values(
                attached_prospect_id=prospect_id, status="attached",
            )
            if not c.scalar(stmt.returning(orphan.id)):
                return False
            c.execute(prospects_table.update().where(
                prospects_table.c.id == prospect_id, prospects_table.c.status.in_(("new", "sent", "contacted")),
            ).values(status="replied"))
            return True

    def ignore_orphaned_reply(self, orphan_id: str, *, tenant_id: Optional[str] = None) -> bool:
        with self._holder.conn() as c:
            stmt = select(orphaned_replies_table.c.id).where(orphaned_replies_table.c.id == orphan_id)
            if tenant_id is not None:
                stmt = stmt.where(orphaned_replies_table.c.tenant_id == tenant_id)
            existing = c.execute(stmt).first()
            if not existing:
                return False
            c.execute(orphaned_replies_table.update().where(
                orphaned_replies_table.c.id == orphan_id).values(status="ignored"))
            return True

    # ── Engagements ───────────────────────────────────────────────────────

    def save_engagement(
        self, engagement: Engagement, *, tenant_id: Optional[str] = None, enforce_plan: bool = False,
    ) -> None:
        values = {
            "id": engagement.id,
            "tenant_id": tenant_id or getattr(engagement, "tenant_id", None),
            "customer_name": engagement.customer_name,
            "offer": engagement.offer,
            "icp_description": engagement.icp_description,
            "icp_filters": dict(engagement.icp_filters),
            "booking_url": engagement.booking_url,
            "monthly_meeting_target": engagement.monthly_meeting_target,
            "price_per_outcome_cents": engagement.price_per_outcome_cents,
            "monthly_budget_cents": engagement.monthly_budget_cents,
            "status": engagement.status,
            "created_at": engagement.created_at,
            "metadata_json": dict(engagement.metadata),
        }
        with self._holder.conn() as c:
            if enforce_plan:
                # Serialize only this workspace, including when it has no existing campaigns.
                if c.dialect.name == "sqlite" and not c.connection.driver_connection.in_transaction:
                    c.exec_driver_sql("BEGIN IMMEDIATE")
                tenant = c.execute(select(tenants_table).where(
                    tenants_table.c.id == tenant_id,
                ).with_for_update()).first()
                if not tenant:
                    raise CampaignLimitExceeded("The workspace is no longer available.")
                limits = get_plan_limits(effective_plan(tenant))
                active = c.scalar(select(func.count()).select_from(engagements_table).where(
                    engagements_table.c.tenant_id == tenant_id, engagements_table.c.status != "cancelled",
                ))
                if active >= limits.max_campaigns:
                    raise CampaignLimitExceeded(
                        f"Plan '{limits.plan}' allows {limits.max_campaigns} campaign(s). Upgrade to add more."
                    )
                c.execute(engagements_table.insert().values(**values))
                return
            existing = c.execute(
                select(engagements_table.c.id).where(engagements_table.c.id == engagement.id)
            ).first()
            if existing:
                # A settings save must never undo an archive, even with a stale read.
                values["status"] = case((engagements_table.c.status == "cancelled", "cancelled"),
                                        else_=engagement.status)
                c.execute(engagements_table.update().where(engagements_table.c.id == engagement.id).values(**values))
            else:
                c.execute(engagements_table.insert().values(**values))

    def audience_confirmed(self, engagement_id: str) -> bool:
        p, a = prospects_table.c, audience_confirmations.c
        missing = select(p.id).where(
            p.engagement_id == engagement_id,
            p.status.in_(("new", "contacted", "sent")),
            func.nullif(func.trim(p.email), "").is_not(None),
            ~select(a.prospect_id).where(
                a.engagement_id == engagement_id, a.prospect_id == p.id, a.email == func.lower(func.trim(p.email)),
            ).exists(),
        )
        with self._holder.conn() as c:
            return not c.scalar(select(missing.exists()))

    @staticmethod
    def _audience_revision(c: Connection, engagement_id: str, *, lock: bool = False) -> str:
        """Fingerprint the reviewed recipients independently of count and presentation order."""
        import hashlib
        p = prospects_table.c
        stmt = select(p.id, p.email, p.status).where(p.engagement_id == engagement_id).order_by(p.id)
        if lock:
            stmt = stmt.with_for_update()
        digest = hashlib.sha256(engagement_id.encode())
        with c.execute(stmt.execution_options(yield_per=500)) as rows:
            for person, email, status in rows:
                eligible = status in {"new", "contacted", "sent"}
                item = [person, (email or "").strip().lower(), eligible]
                digest.update(_json.dumps(item, separators=(",", ":")).encode() + b"\n")
        return digest.hexdigest()

    def audience_revision(self, engagement_id: str) -> str:
        with self._holder.conn() as c:
            return self._audience_revision(c, engagement_id)

    def activate_audience(
        self, engagement_id: str, *, tenant_id: str, operator_id: str, expected_contacts: int,
        expected_revision: str,
    ) -> bool:
        """Record the exact reviewed addresses and activation in one campaign transaction."""
        from uuid import uuid4

        e, p = engagements_table.c, prospects_table.c
        with self._campaign_write(engagement_id) as (c, owner):
            if tenant_id != owner:
                return False
            scope = p.engagement_id == engagement_id
            count = c.scalar(select(func.count()).select_from(prospects_table).where(scope))
            if (count != expected_contacts or count < 1 or not expected_revision
                    or self._audience_revision(c, engagement_id, lock=True) != expected_revision):
                return False
            stmt = engagements_table.update().where(
                e.id == engagement_id, e.tenant_id == tenant_id, e.status != "cancelled",
            ).values(status="active")
            if not c.scalar(stmt.returning(e.id)):
                return False
            event_id = "audience_" + uuid4().hex
            now = datetime.now(timezone.utc)
            insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
            reviewed = select(
                p.engagement_id, p.id, func.lower(func.trim(p.email)), literal(event_id),
                literal(now, type_=DateTime(timezone=True)),
            ).where(scope, p.status.in_(("new", "contacted", "sent")),
                    func.nullif(func.trim(p.email), "").is_not(None))
            record = insert(audience_confirmations).from_select(
                ["engagement_id", "prospect_id", "email", "event_id", "confirmed_at"], reviewed,
            )
            c.execute(record.on_conflict_do_update(
                index_elements=["prospect_id"],
                set_={"email": record.excluded.email, "event_id": event_id, "confirmed_at": now},
                where=audience_confirmations.c.email != record.excluded.email,
            ))
            c.execute(events_table.insert().values(
                id=event_id, kind=EventKind.AUDIENCE_CONFIRMED.value, engagement_id=engagement_id,
                occurred_at=now, payload={"operator_id": operator_id, "contact_count": count,
                                          "audience_revision": expected_revision},
            ))
            return True

    def set_campaign_status(self, engagement_id: str, *, tenant_id: str, status: str) -> bool:
        """Do not revive an archived campaign or overwrite concurrent changes to its settings."""
        if status not in {"active", "paused", "cancelled"}:
            raise ValueError("Unknown campaign status")
        e = engagements_table.c
        stmt = engagements_table.update().where(e.id == engagement_id, e.tenant_id == tenant_id)
        if status != "cancelled":
            stmt = stmt.where(e.status != "cancelled")
        with self._holder.conn() as c:
            return c.scalar(stmt.values(status=status).returning(e.id)) is not None

    def get_engagement(self, engagement_id: str, *, tenant_id: Optional[str] = None) -> Optional[Engagement]:
        with self._holder.conn() as c:
            stmt = select(engagements_table).where(engagements_table.c.id == engagement_id)
            if tenant_id is not None:
                stmt = stmt.where(engagements_table.c.tenant_id == tenant_id)
            row = c.execute(stmt).first()
            return _row_to_engagement(row) if row else None

    def get_engagement_tenant_id(self, engagement_id: str) -> Optional[str]:
        """Return the tenant that owns an engagement without hydrating the public dataclass."""
        with self._holder.conn() as c:
            row = c.execute(
                select(engagements_table.c.tenant_id).where(engagements_table.c.id == engagement_id)
            ).first()
            return row.tenant_id if row else None

    def list_engagements(self, *, status: Optional[str] = None, tenant_id: Optional[str] = None) -> Iterable[Engagement]:
        stmt = select(engagements_table)
        if tenant_id is not None:
            stmt = stmt.where(engagements_table.c.tenant_id == tenant_id)
        if status is not None:
            stmt = stmt.where(engagements_table.c.status == status)
        with self._holder.conn() as c:
            return [_row_to_engagement(r) for r in c.execute(stmt).all()]

    # ── Agents ────────────────────────────────────────────────────────────

    def save_agent(self, agent: Agent, *, tenant_id: Optional[str] = None) -> None:
        if tenant_id is None:
            with self._holder.conn() as c:
                row = c.execute(
                    select(engagements_table.c.tenant_id).where(
                        engagements_table.c.id == agent.engagement_id
                    )
                ).first()
                tenant_id = row.tenant_id if row else None
        values = {
            "id": agent.id,
            "tenant_id": tenant_id,
            "engagement_id": agent.engagement_id,
            "runner_kind": agent.runner_kind,
            "config": dict(agent.config),
            "status": agent.status,
            "created_at": agent.created_at,
        }
        with self._holder.conn() as c:
            existing = c.execute(select(agents_table.c.id).where(agents_table.c.id == agent.id)).first()
            if existing:
                c.execute(agents_table.update().where(agents_table.c.id == agent.id).values(**values))
            else:
                c.execute(agents_table.insert().values(**values))

    def get_agent(self, agent_id: str) -> Optional[Agent]:
        with self._holder.conn() as c:
            row = c.execute(select(agents_table).where(agents_table.c.id == agent_id)).first()
            return _row_to_agent(row) if row else None

    def list_agents(self, engagement_id: str) -> Iterable[Agent]:
        with self._holder.conn() as c:
            return [_row_to_agent(r) for r in c.execute(
                select(agents_table).where(agents_table.c.engagement_id == engagement_id)
            ).all()]

    # ── Prospects ─────────────────────────────────────────────────────────

    def prospect_counts(self, engagement_id: str) -> tuple[int, int]:
        has_email = func.nullif(func.trim(prospects_table.c.email), "")
        stmt = select(func.count(), func.count(has_email)).select_from(prospects_table).where(
            prospects_table.c.engagement_id == engagement_id
        )
        with self._holder.conn() as c:
            total, with_email = c.execute(stmt).one()
        return total, with_email

    def import_prospects(
        self, engagement_id: str, prospects: list[Prospect], *, max_total: Optional[int] = None,
        account: Optional[Account] = None,
    ) -> int:
        """One all-or-nothing import. The caller normalizes and deduplicates the file."""
        if not prospects:
            return 0
        with self._campaign_write(engagement_id) as (c, tenant_id):
            existing = {
                email.strip().lower() for email in c.scalars(
                    select(prospects_table.c.email).where(prospects_table.c.engagement_id == engagement_id)
                ) if email
            }
            new = [p for p in prospects if p.email not in existing]
            if not new:
                return 0
            if max_total is not None:
                if tenant_id:
                    tenant = c.execute(select(tenants_table).where(tenants_table.c.id == tenant_id)).first()
                    max_total = min(max_total, get_plan_limits(effective_plan(tenant)).max_leads_total)
                current = c.scalar(select(func.count()).select_from(prospects_table).where(
                    prospects_table.c.tenant_id == tenant_id
                ))
                if current + len(new) > max_total:
                    raise ProspectLimitExceeded(f"Plan allows {max_total} leads total (currently {current}). "
                                                f"This file would add {len(new)}. No changes were made.")
            if account is not None:
                if account.tenant_id != tenant_id or account.engagement_id != engagement_id:
                    raise ValueError("Account must belong to the imported campaign")
                insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
                statement = insert(accounts_table).values(
                    id=account.id, tenant_id=tenant_id, engagement_id=engagement_id,
                    company_domain=account.company_domain, company_name=account.company_name,
                    created_at=account.created_at, updated_at=account.updated_at, evidence_json=[],
                )
                c.execute(statement.on_conflict_do_update(
                    index_elements=["id"],
                    set_={"updated_at": account.updated_at,
                          "company_name": account.company_name or accounts_table.c.company_name},
                ))
            scope = suppression_scope(engagement_id, tenant_id)
            p_cols = prospects_table.c
            owner = p_cols.tenant_id == tenant_id if tenant_id else p_cols.engagement_id == engagement_id
            for start in range(0, len(new), 500):
                batch = new[start:start + 500]
                addresses = [p.email for p in batch]
                suppressed = set(c.scalars(select(suppressions_table.c.address).where(
                    suppressions_table.c.scope == scope, suppressions_table.c.address.in_(addresses),
                )))
                # Include opt-outs recorded before the suppression table existed.
                normalized = func.lower(func.trim(p_cols.email))
                suppressed.update(c.scalars(select(normalized).where(
                    owner, p_cols.status == "unsubscribed", normalized.in_(addresses),
                )))
                c.execute(prospects_table.insert(), [
                    {"id": p.id, "tenant_id": tenant_id, "engagement_id": engagement_id,
                     "email": p.email, "full_name": p.full_name, "company": p.company, "title": p.title,
                     "raw": dict(p.raw), "research": dict(p.research),
                     "status": "unsubscribed" if p.email in suppressed else p.status,
                     "created_at": p.created_at}
                    for p in batch
                ])
            return len(new)

    def save_prospect(self, prospect: Prospect, *, tenant_id: Optional[str] = None) -> None:
        if tenant_id is None:
            with self._holder.conn() as c:
                row = c.execute(
                    select(engagements_table.c.tenant_id).where(
                        engagements_table.c.id == prospect.engagement_id
                    )
                ).first()
                tenant_id = row.tenant_id if row else None
        values = {
            "id": prospect.id,
            "tenant_id": tenant_id,
            "engagement_id": prospect.engagement_id,
            "email": prospect.email,
            "full_name": prospect.full_name,
            "company": prospect.company,
            "title": prospect.title,
            "raw": dict(prospect.raw),
            "research": dict(prospect.research),
            "status": prospect.status,
            "created_at": prospect.created_at,
        }
        with self._holder.conn() as c:
            existing = c.execute(select(prospects_table.c.id).where(prospects_table.c.id == prospect.id)).first()
            if existing:
                # A stale save cannot restore eligibility after a withdrawal or review hold.
                old_status = prospects_table.c.status
                values["status"] = case(
                    (old_status == "unsubscribed", "unsubscribed"),
                    ((old_status == "delivery_review") & literal(prospect.status in {"new", "contacted", "sent"}),
                     "delivery_review"),
                    else_=prospect.status,
                )
                c.execute(prospects_table.update().where(prospects_table.c.id == prospect.id).values(**values))
            else:
                c.execute(prospects_table.insert().values(**values))

    def get_prospect(self, prospect_id: str) -> Optional[Prospect]:
        with self._holder.conn() as c:
            row = c.execute(select(prospects_table).where(prospects_table.c.id == prospect_id)).first()
            return _row_to_prospect(row) if row else None

    def count_prospects_for_tenant(self, tenant_id: str) -> int:
        from sqlalchemy import func

        stmt = (
            select(func.count())
            .select_from(prospects_table)
            .where(prospects_table.c.tenant_id == tenant_id)
        )
        with self._holder.conn() as c:
            return int(c.execute(stmt).scalar() or 0)

    # ── Accounts ──────────────────────────────────────────────────────────

    def save_account(self, account) -> None:
        from engine.core.types import Account as _Account

        values = {
            "id": account.id,
            "tenant_id": account.tenant_id,
            "engagement_id": account.engagement_id,
            "company_domain": account.company_domain,
            "company_name": account.company_name,
            "evidence_json": list(account.evidence or []),
            "created_at": account.created_at,
            "updated_at": account.updated_at,
        }
        with self._holder.conn() as c:
            existing = c.execute(select(accounts_table.c.id).where(accounts_table.c.id == account.id)).first()
            if existing:
                c.execute(accounts_table.update().where(accounts_table.c.id == account.id).values(**values))
            else:
                c.execute(accounts_table.insert().values(**values))

    def get_account(self, account_id: str):
        with self._holder.conn() as c:
            row = c.execute(select(accounts_table).where(accounts_table.c.id == account_id)).first()
            return _row_to_account(row) if row else None

    def list_accounts(self, engagement_id: str, *, tenant_id: str):
        stmt = (
            select(accounts_table)
            .where(accounts_table.c.engagement_id == engagement_id)
            .where(accounts_table.c.tenant_id == tenant_id)
            .order_by(accounts_table.c.company_domain)
        )
        with self._holder.conn() as c:
            return [_row_to_account(r) for r in c.execute(stmt).all()]

    def list_prospects(
        self,
        engagement_id: str,
        *,
        status: Optional[str] = None,
        limit: int = 100,
        tenant_id: Optional[str] = None,
        cursor: Optional[str] = None,  # M10: keyset pagination
        unplanned_only: bool = False,
    ) -> Iterable[Prospect]:
        stmt = select(prospects_table).where(prospects_table.c.engagement_id == engagement_id)
        if tenant_id is not None:
            stmt = stmt.where(prospects_table.c.tenant_id == tenant_id)
        if status is not None:
            stmt = stmt.where(prospects_table.c.status == status)
        if unplanned_only:
            # Exclude claimed and rejected first steps BEFORE applying the batch limit.
            planned = select(jobs_table.c.prospect_id).where(
                jobs_table.c.engagement_id == engagement_id,
                jobs_table.c.kind == JobKind.EMAIL_SEND.value,
                jobs_table.c.prospect_id.is_not(None),
            )
            stmt = stmt.where(prospects_table.c.id.not_in(planned),
                              func.nullif(func.trim(prospects_table.c.email), "").is_not(None))
        if cursor is not None:
            stmt = stmt.where(prospects_table.c.id > cursor)
        stmt = stmt.order_by(prospects_table.c.id).limit(limit)
        with self._holder.conn() as c:
            return [_row_to_prospect(r) for r in c.execute(stmt).all()]

    def sequence_progress(
        self, engagement_id: str, *, delays: list[int], now: datetime, limit: int,
    ) -> tuple[int, list[tuple[Prospect, int]]]:
        """Select due follow-ups before applying the batch size. No rolling event window."""
        from engine.services.inbound import deferred

        e, j, p = events_table.c, jobs_table.c, prospects_table.c
        outbound = (
            select(e.prospect_id, func.count().label("sent"), func.max(e.occurred_at).label("latest"))
            .outerjoin(jobs_table, j.id == e.job_id)
            .where(e.engagement_id == engagement_id, e.kind == EventKind.EMAIL_SENT.value,
                   or_(j.kind.is_(None), j.kind == JobKind.EMAIL_SEND.value))
            .group_by(e.prospect_id).subquery()
        )
        history = outbound.c
        with self._holder.conn() as c:
            total = int(c.scalar(select(func.coalesce(func.sum(history.sent), 0))))
            if not total or not delays or limit < 1:
                return total, []
            eligible = or_(*(
                (history.sent == step) & (history.latest <= now - timedelta(days=days))
                for step, days in enumerate(delays, start=1)
            ))
            planned = select(j.id).where(
                j.engagement_id == engagement_id, j.prospect_id == p.id, j.kind == JobKind.EMAIL_SEND.value,
                j.payload["step"].as_string().cast(String) == (history.sent + 1).cast(String),
            ).exists()
            stmt = (select(prospects_table, history.sent)
                    .join(outbound, history.prospect_id == p.id)
                    .where(p.engagement_id == engagement_id, p.status == "contacted",
                           func.nullif(func.trim(p.email), "").is_not(None), eligible, ~planned)
                    .order_by(history.latest, p.id))
            due = []
            with c.execute(stmt.execution_options(yield_per=limit)) as rows:
                for row in rows:
                    contact = _row_to_prospect(row)
                    if not deferred(contact.raw, now):
                        due.append((contact, int(row.sent)))
                    if len(due) == limit:
                        break
            return total, due

    def list_prospects_cursor(
        self,
        engagement_id: str,
        *,
        cursor: Optional[str] = None,
        limit: int = 50,
        tenant_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> "tuple[list[Prospect], Optional[str]]":
        """M10: keyset cursor pagination. Returns (items, next_cursor)."""
        stmt = select(prospects_table).where(prospects_table.c.engagement_id == engagement_id)
        if tenant_id is not None:
            stmt = stmt.where(prospects_table.c.tenant_id == tenant_id)
        if status:
            stmt = stmt.where(prospects_table.c.status == status)
        if cursor:
            stmt = stmt.where(prospects_table.c.id > cursor)
        stmt = stmt.order_by(prospects_table.c.id.asc()).limit(limit + 1)
        with self._holder.conn() as c:
            rows = c.execute(stmt).all()
        has_more = len(rows) > limit
        items = [_row_to_prospect(r) for r in rows[:limit]]
        next_cursor = items[-1].id if has_more and items else None
        return items, next_cursor

    # ── Jobs ──────────────────────────────────────────────────────────────

    @staticmethod
    def _job_values(job: Job) -> dict[str, Any]:
        return {
            "id": job.id, "engagement_id": job.engagement_id,
            "agent_id": job.agent_id, "kind": job.kind.value,
            "payload": dict(job.payload), "state": job.state,
            "prospect_id": job.prospect_id, "parent_job_id": job.parent_job_id,
            "requires_approval": job.requires_approval,
            "scheduled_for": job.scheduled_for, "not_before": job.not_before,
            "attempt": job.attempt, "max_attempts": job.max_attempts,
            "last_error": job.last_error, "result": dict(job.result),
            "created_at": job.created_at, "updated_at": job.updated_at,
        }

    def create_job_once(self, job: Job) -> bool:
        """Only the winning planner may publish JOB_CREATED."""
        with self._holder.conn() as c:
            values = self._job_values(job)
            values["tenant_id"] = c.scalar(select(engagements_table.c.tenant_id).where(
                engagements_table.c.id == job.engagement_id
            ))
            insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
            stmt = insert(jobs_table).values(**values).on_conflict_do_nothing(index_elements=["id"])
            return c.scalar(stmt.returning(jobs_table.c.id)) is not None

    def update_job_if_current(self, job: Job, *, previous: str, active: bool = False) -> bool:
        """Compare-and-set on state and revision. Never revive another worker's stale copy."""
        stmt = jobs_table.update().where(
            jobs_table.c.id == job.id, jobs_table.c.engagement_id == job.engagement_id,
            jobs_table.c.state == previous, jobs_table.c.updated_at == job.updated_at,
        )
        if active:
            stmt = stmt.where(select(engagements_table.c.id).where(
                engagements_table.c.id == job.engagement_id,
                engagements_table.c.status == "active",
            ).exists())
        now = datetime.now(timezone.utc)
        values = self._job_values(job)
        values["updated_at"] = now
        with self._holder.conn() as c:
            changed = c.scalar(stmt.values(**values).returning(jobs_table.c.id)) is not None
        if changed:
            job.updated_at = now
        return changed

    def save_job(self, job: Job) -> None:
        """Persist an already claimed job or seed a new one."""
        job.updated_at = datetime.now(timezone.utc)
        values = self._job_values(job)
        with self._holder.conn() as c:
            values["tenant_id"] = c.scalar(select(engagements_table.c.tenant_id).where(
                engagements_table.c.id == job.engagement_id
            ))
            insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
            stmt = insert(jobs_table).values(**values)
            c.execute(stmt.on_conflict_do_update(index_elements=["id"], set_=values))

    def get_job(self, job_id: str) -> Optional[Job]:
        with self._holder.conn() as c:
            row = c.execute(select(jobs_table).where(jobs_table.c.id == job_id)).first()
            return _row_to_job(row) if row else None

    def list_due_jobs(
        self,
        *,
        limit: int = 100,
        engagement_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
    ) -> Iterable[Job]:
        now = datetime.now(timezone.utc)
        stmt = (
            select(jobs_table)
            .where(jobs_table.c.state.in_(("pending", "approved")))
            .where(jobs_table.c.scheduled_for <= now)
            .where((jobs_table.c.not_before.is_(None)) | (jobs_table.c.not_before <= now))
        )
        if engagement_id is not None:
            stmt = stmt.where(jobs_table.c.engagement_id == engagement_id)
        if tenant_id is not None:
            stmt = stmt.join(
                engagements_table,
                jobs_table.c.engagement_id == engagements_table.c.id,
            ).where(engagements_table.c.tenant_id == tenant_id)
        stmt = stmt.order_by(jobs_table.c.scheduled_for).limit(limit)
        with self._holder.conn() as c:
            return [_row_to_job(r) for r in c.execute(stmt).all()]

    def mark_delivery_unknown(self, job: Job) -> bool:
        """Commit the reconciliation marker, quota and event together for one running revision."""
        from engine.core.state import JobState

        j, d = jobs_table.c, delivery_reservations.c
        now = datetime.now(timezone.utc)
        message = "Delivery outcome unknown. Check Sent before taking any further action."
        state = JobState.DELIVERY_UNKNOWN.value
        with self._holder.conn() as c:
            stmt = jobs_table.update().where(
                j.id == job.id, j.engagement_id == job.engagement_id,
                j.updated_at == job.updated_at, j.state == JobState.RUNNING.value,
            ).values(state=state, result={"delivery_unknown": True}, last_error=message, updated_at=now)
            if c.scalar(stmt.returning(j.id)) is None:
                return False
            c.execute(delivery_reservations.update().where(
                d.job_id == job.id, d.outcome == "running",
            ).values(outcome="unknown"))
            c.execute(events_table.insert().values(
                id="unknown_" + job.id, kind=EventKind.DELIVERY_UNKNOWN.value,
                engagement_id=job.engagement_id, prospect_id=job.prospect_id, job_id=job.id,
                payload={"requires_reconciliation": True}, occurred_at=now,
            ))
        job.updated_at, job.state, job.last_error = now, state, message
        job.result = {"delivery_unknown": True}
        return True

    def interrupted_deliveries(
        self, cutoff: datetime, *, tenant_id: Optional[str], engagement_id: Optional[str],
    ):
        j = jobs_table.c
        stmt = select(jobs_table).where(
            j.state == "running", j.kind.in_((JobKind.EMAIL_SEND.value, JobKind.EMAIL_REPLY_SEND.value)),
            j.updated_at < cutoff,
        )
        if engagement_id is not None:
            stmt = stmt.where(j.engagement_id == engagement_id)
        if tenant_id is not None:
            stmt = stmt.where(j.tenant_id == tenant_id)
        with self._holder.conn() as c:
            return [_row_to_job(row) for row in c.execute(stmt.order_by(j.updated_at).limit(100))]

    def count_jobs(self, engagement_id: str, state: str) -> int:
        with self._holder.conn() as c:
            return int(c.scalar(select(func.count()).select_from(jobs_table).where(
                jobs_table.c.engagement_id == engagement_id, jobs_table.c.state == state,
            )))

    def list_jobs_by_state(
        self,
        state: str,
        *,
        engagement_id: Optional[str] = None,
        limit: int = 100,
    ) -> Iterable[Job]:
        stmt = select(jobs_table).where(jobs_table.c.state == state)
        if engagement_id is not None:
            stmt = stmt.where(jobs_table.c.engagement_id == engagement_id)
        stmt = stmt.order_by(jobs_table.c.scheduled_for).limit(limit)
        with self._holder.conn() as c:
            return [_row_to_job(r) for r in c.execute(stmt).all()]

    # ── Replies ───────────────────────────────────────────────────────────

    def claim_reply_polls(self, *, limit: int = 5) -> list[tuple[str, str]]:
        """One campaign per due mailbox, rotating across active campaigns with accepted threads.

        No Google requests inside the transaction. A lost task becomes eligible on
        the next pass. Overlapping beat instances cannot both claim the same slot.
        """
        now = datetime.now(timezone.utc)
        e, m, a, p, r = (events_table.c, mailboxes_table.c, engagements_table.c,
                         prospects_table.c, reply_poll_schedule.c)
        opt, u = reply_monitors.c, users_table.c
        next_campaign = func.coalesce(
            func.min(case((a.id > r.campaign_id, a.id))), func.min(a.id),
        ).label("campaign_id")
        candidates = (select(m.id, next_campaign)
            .select_from(events_table)
            .join(engagements_table, a.id == e.engagement_id)
            .join(prospects_table, (p.id == e.prospect_id) & (p.engagement_id == a.id))
            .join(mailboxes_table, (m.id == e.payload["mailbox_id"].as_string()) & (m.tenant_id == a.tenant_id))
            .join(reply_monitors, (opt.mailbox_id == m.id) & (opt.tenant_id == m.tenant_id)
                  & (opt.user_id == m.user_id))
            .join(users_table, (u.id == opt.user_id) & (u.tenant_id == opt.tenant_id))
            .outerjoin(reply_poll_schedule, r.mailbox_id == m.id)
            .where(u.role == "owner", u.is_active.is_(True), a.status == "active",
                   m.status.in_(("active", "warming")), m.provider == "gmail",
                   monitored_receipt(),
                   or_(r.next_due.is_(None), r.next_due <= now))
            .group_by(m.id, r.next_due)
            .order_by(r.next_due.asc().nulls_first(), m.id).limit(limit))
        claimed = []
        with self._holder.conn() as c:
            insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
            for mailbox, campaign in c.execute(candidates).all():
                next_due = now + timedelta(minutes=5)
                stmt = insert(reply_poll_schedule).values(
                    mailbox_id=mailbox, campaign_id=campaign, next_due=next_due,
                ).on_conflict_do_update(
                    index_elements=["mailbox_id"],
                    set_={"campaign_id": campaign, "next_due": next_due}, where=r.next_due <= now,
                )
                if c.scalar(stmt.returning(r.mailbox_id)):
                    claimed.append((campaign, mailbox))
        return claimed

    def pollable_threads(self, engagement_id: str, mailbox_id: Optional[str], *, after: str, limit: int,
                         monitored: bool = False):
        """Page through actual sends. Unrelated events and unsent CSV rows cannot hide a thread."""
        thread = events_table.c.payload["gmail_thread_id"].as_string()
        query = (
            select(prospects_table, thread.label("thread_id"))
            .join(events_table, events_table.c.prospect_id == prospects_table.c.id)
            .where(events_table.c.engagement_id == engagement_id,
                   prospects_table.c.engagement_id == engagement_id,
                   prospects_table.c.engagement_id == events_table.c.engagement_id)
        )
        if monitored:
            query = query.where(monitored_receipt())
        else:
            query = query.where(events_table.c.kind == EventKind.EMAIL_SENT.value,
                prospects_table.c.status.in_(("sent", "contacted", "new", "replied", "delivery_review")),
                prospects_table.c.email.is_not(None), thread.is_not(None), thread != "")
        if mailbox_id:
            query = query.where(events_table.c.payload["mailbox_id"].as_string() == mailbox_id)
        # Some providers return multiple acceptances on a single thread. Group in a
        # narrow subquery so Postgres never has to compare entire JSON values.
        keys = query.with_only_columns(events_table.c.prospect_id, thread.label("tid")).distinct().subquery()
        stmt = (select(prospects_table, keys.c.tid).join(keys, keys.c.prospect_id == prospects_table.c.id)
                .order_by(keys.c.tid, keys.c.prospect_id).limit(limit))
        if after:
            stmt = stmt.where(keys.c.tid > after)
        with self._holder.conn() as c:
            return [(_row_to_prospect(r), r.tid) for r in c.execute(stmt)]

    def claim_receipt(self, receipt_id: str, *, engagement_id: str, mailbox_id: Optional[str],
                      thread_id: str, rfc_message_id: str, subject: str) -> bool:
        """Acquire a short processing lease before classification. No DB lock during I/O."""
        t = mail_receipts_table
        now = datetime.now(timezone.utc)
        with self._holder.conn() as c:
            insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
            stmt = insert(t).values(
                id=receipt_id, engagement_id=engagement_id, mailbox_id=mailbox_id, thread_id=thread_id,
                rfc_message_id=rfc_message_id, subject=subject, outcome="processing", updated_at=now,
            ).on_conflict_do_update(
                index_elements=["id"], set_={"updated_at": now},
                where=(t.c.outcome == "processing") & (t.c.updated_at < now - timedelta(minutes=10)),
            )
            return c.scalar(stmt.returning(t.c.id)) is not None

    def hold_delivery_report(self, receipt_id: str, engagement_id: str, prospect_id: str) -> None:
        """A mismatched report is neither a human response nor proof of a bounce."""
        p, m = prospects_table.c, mail_receipts_table.c
        with self._campaign_write(engagement_id) as (c, tenant):
            claim = mail_receipts_table.update().where(
                m.id == receipt_id, m.engagement_id == engagement_id, m.outcome == "processing",
            ).values(outcome="review", updated_at=datetime.now(timezone.utc))
            if not c.scalar(claim.returning(m.id)):
                return
            c.execute(prospects_table.update().where(
                p.id == prospect_id, p.engagement_id == engagement_id,
                p.status.in_(("new", "contacted", "sent")),
            ).values(status="delivery_review"))

    def finish_receipt(self, receipt_id: str, outcome: str, reply_id: Optional[str] = None) -> None:
        t = mail_receipts_table
        with self._holder.conn() as c:
            c.execute(t.update().where(t.c.id == receipt_id).values(
                outcome=outcome, reply_id=reply_id, updated_at=datetime.now(timezone.utc),
            ))

    def reply_origin(self, reply_id: str) -> dict | None:
        t = mail_receipts_table
        with self._holder.conn() as c:
            row = c.execute(select(t).where(t.c.reply_id == reply_id)).mappings().first()
            return dict(row) if row else None

    def suppress_address(self, engagement_id: str, email: str) -> None:
        """Keep one workspace opt-out, including when the originating campaign is archived."""
        address = (email or "").strip().lower()
        if not address:
            return
        with self._campaign_write(engagement_id) as (c, tenant):
            self._suppress(c, engagement_id, tenant, address)

    @staticmethod
    def _suppress(c: Connection, engagement_id: str, tenant: Optional[str], address: str) -> None:
        p = prospects_table.c
        scope = suppression_scope(engagement_id, tenant)
        owner = p.tenant_id == tenant if tenant else p.engagement_id == engagement_id
        insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
        c.execute(insert(suppressions_table).values(
            scope=scope, address=address, created_at=datetime.now(timezone.utc),
        ).on_conflict_do_nothing(index_elements=["scope", "address"]))
        c.execute(prospects_table.update().where(
            owner, func.lower(func.trim(p.email)) == address,
        ).values(status="unsubscribed"))

    def address_suppressed(self, engagement_id: str, email: str) -> bool:
        p, s = prospects_table.c, suppressions_table.c
        tenant = self.get_engagement_tenant_id(engagement_id)
        scope = suppression_scope(engagement_id, tenant)
        address = (email or "").strip().lower()
        owner = p.tenant_id == tenant if tenant else p.engagement_id == engagement_id
        with self._holder.conn() as c:
            registered = select(s.address).where(s.scope == scope, s.address == address).exists()
            legacy = select(p.id).where(owner, p.status == "unsubscribed",
                                        func.lower(func.trim(p.email)) == address).exists()
            return bool(c.scalar(select(registered | legacy)))

    def count_replies(self, engagement_id: str, *, status: str) -> int:
        with self._holder.conn() as c:
            return int(c.scalar(select(func.count()).select_from(replies_table).where(
                replies_table.c.engagement_id == engagement_id, replies_table.c.status == status,
            )))

    def campaign_export(self, engagement_id: str, tenant_id: str):
        from engine.storage.handoff import stream_snapshot
        return stream_snapshot(self._holder.engine, engagement_id, tenant_id)

    @staticmethod
    def _reply_values(reply: Reply) -> dict:
        return {
            "id": reply.id, "engagement_id": reply.engagement_id,
            "prospect_id": reply.prospect_id, "job_id": reply.job_id,
            "snippet": reply.snippet, "classification": reply.classification,
            "suggested_reply": reply.suggested_reply, "status": reply.status,
            "received_at": reply.received_at, "external_message_id": reply.external_message_id,
        }

    def commit_inbound_reply(self, reply: Reply, event: Event, receipt_id: str) -> None:
        """Commit the reply, its mailbox origin, stop decision and receipt together."""
        p, m = prospects_table.c, mail_receipts_table.c
        with self._campaign_write(reply.engagement_id) as (c, tenant):
            claim = mail_receipts_table.update().where(
                m.id == receipt_id, m.engagement_id == reply.engagement_id,
                m.outcome == "processing", m.reply_id.is_(None),
            ).values(outcome="reply", reply_id=reply.id, updated_at=datetime.now(timezone.utc))
            if not c.scalar(claim.returning(m.id)):
                raise ValueError("This message is no longer awaiting processing.")
            person = (p.engagement_id == reply.engagement_id) & (p.id == reply.prospect_id)
            email = c.scalar(select(p.email).where(person).with_for_update())
            if not email or not email.strip():
                raise ValueError("Reply contact is no longer available.")
            if reply.classification in {"unsubscribe", "do_not_contact"}:
                self._suppress(c, reply.engagement_id, tenant, email.strip().lower())
            else:
                c.execute(prospects_table.update().where(
                    person, p.status.in_(("new", "sent", "contacted", "delivery_review")),
                ).values(status="replied"))
            c.execute(replies_table.insert().values(**self._reply_values(reply)))
            c.execute(events_table.insert().values(
                id=event.id, kind=event.kind.value, engagement_id=event.engagement_id,
                prospect_id=event.prospect_id, job_id=event.job_id, occurred_at=event.occurred_at,
                payload=dict(event.payload),
            ))

    def save_reply(self, reply: Reply) -> None:
        values = self._reply_values(reply)
        with self._holder.conn() as c:
            existing = c.execute(select(replies_table.c.id).where(replies_table.c.id == reply.id)).first()
            if existing:
                c.execute(replies_table.update().where(replies_table.c.id == reply.id).values(**values))
            else:
                c.execute(replies_table.insert().values(**values))

    def edit_pending_reply(self, reply_id: str, *, draft: Optional[str] = None, discard: bool = False) -> bool:
        """Do not overwrite a reply after a send has started."""
        r, j = replies_table.c, jobs_table.c
        claimed = select(j.id).where(j.id == "reply_send_" + reply_id, j.state != "failed").exists()
        values = {"status": "discarded"} if discard else {"suggested_reply": draft or ""}
        with self._holder.conn() as c:
            stmt = replies_table.update().where(
                r.id == reply_id, r.status.in_(("pending", "approved")), ~claimed,
            ).values(**values)
            return c.scalar(stmt.returning(r.id)) is not None

    def finalize_reply(self, reply_id: str, *, body: Optional[str] = None) -> bool:
        """A single transition and its event commit together, even on double approval."""
        r = replies_table.c
        values = {"status": "sent"}
        if body is not None:
            values["suggested_reply"] = body
        with self._holder.conn() as c:
            row = c.execute(replies_table.update().where(
                r.id == reply_id, r.status.in_(("pending", "approved")),
            ).values(**values).returning(r.engagement_id, r.prospect_id)).first()
            if not row:
                return False
            c.execute(events_table.insert().values(
                id="reply_sent_" + reply_id, kind=EventKind.REPLY_SENT.value,
                engagement_id=row.engagement_id, prospect_id=row.prospect_id,
                job_id="reply_send_" + reply_id if body is not None else None,
                payload={"reply_id": reply_id, "source": "provider" if body is not None else "operator"},
                occurred_at=datetime.now(timezone.utc),
            ))
            return True

    def get_reply(self, reply_id: str) -> Optional[Reply]:
        with self._holder.conn() as c:
            row = c.execute(select(replies_table).where(replies_table.c.id == reply_id)).first()
            return _row_to_reply(row) if row else None

    def list_replies(
        self, engagement_id: str, *, status: Optional[str] = None, limit: int = 100,
    ) -> Iterable[Reply]:
        stmt = select(replies_table).where(replies_table.c.engagement_id == engagement_id)
        if status is not None:
            stmt = stmt.where(replies_table.c.status == status)
        stmt = stmt.order_by(replies_table.c.received_at.desc()).limit(limit)
        with self._holder.conn() as c:
            return [_row_to_reply(r) for r in c.execute(stmt).all()]

    def get_reply_by_external_id(
        self, external_message_id: str, *, engagement_id: str | None = None,
        unlinked_prospect_id: str | None = None,
    ) -> Optional[Reply]:
        stmt = select(replies_table).where(replies_table.c.external_message_id == external_message_id)
        if unlinked_prospect_id is not None:
            m = mail_receipts_table.c
            stmt = stmt.where(
                replies_table.c.prospect_id == unlinked_prospect_id,
                ~select(m.id).where(m.reply_id == replies_table.c.id).exists(),
            )
        if engagement_id is not None:
            stmt = stmt.where(replies_table.c.engagement_id == engagement_id)
        with self._holder.conn() as c:
            row = c.execute(stmt).first()
            return _row_to_reply(row) if row else None

    # ── Meetings ──────────────────────────────────────────────────────────

    def matching_prospects(self, engagement_id: str, email: str):
        """Fetch up to two matches. More than one means attribution is ambiguous."""
        p = prospects_table.c
        with self._holder.conn() as c:
            rows = c.execute(select(prospects_table).where(
                p.engagement_id == engagement_id, func.lower(func.trim(p.email)) == email.strip().lower(),
            ).limit(2))
            return [_row_to_prospect(row) for row in rows]

    def apply_calcom_change(
        self, *, engagement_id: str, prospect_id: str, uid: str, scheduled_for: datetime, cancel: bool,
    ) -> Optional[Meeting]:
        """Only change the booked row with this exact provider identity.

        Legacy rows record the UID as a delimited suffix. Check the full
        marker so that e.g. UID '17' does not match '170'. Missing identity
        requires reconciliation rather than guessing from attendee alone.
        """
        import secrets
        if not uid:
            return None
        m, p = meetings_table.c, prospects_table.c
        with self._campaign_write(engagement_id) as (c, _):
            matches = c.execute(select(meetings_table).where(
                m.engagement_id == engagement_id, m.prospect_id == prospect_id,
                m.notes.startswith("Cal.com booking: "), m.notes.endswith(f"(uid={uid})", autoescape=True),
            ).limit(2)).all()
            if len(matches) != 1:
                return None
            meeting = _row_to_meeting(matches[0])
            if cancel and meeting.status == "cancelled":
                return meeting
            if meeting.status != "booked":
                return None
            if not cancel and meeting.scheduled_for == scheduled_for:
                return meeting
            if not cancel and c.scalar(select(m.id).where(
                m.engagement_id == engagement_id, m.prospect_id == prospect_id,
                m.scheduled_for == scheduled_for, m.id != meeting.id,
            ).limit(1)):
                return None
            values = {"status": "cancelled"} if cancel else {"scheduled_for": scheduled_for}
            row = c.execute(meetings_table.update().where(m.id == meeting.id, m.status == "booked")
                            .values(**values).returning(meetings_table)).first()
            if not row:
                return None
            if cancel:
                other = select(m.id).where(m.prospect_id == prospect_id, m.status.in_(("booked", "qualified")))
                c.execute(prospects_table.update().where(
                    p.id == prospect_id, p.status == "booked", ~other.exists(),
                ).values(status="replied"))
            kind = EventKind.MEETING_CANCELLED if cancel else EventKind.MEETING_RESCHEDULED
            c.execute(events_table.insert().values(
                id="ev_" + secrets.token_hex(10), kind=kind.value, engagement_id=engagement_id,
                prospect_id=prospect_id, occurred_at=datetime.now(timezone.utc),
                payload={"meeting_id": meeting.id, "scheduled_for": scheduled_for.isoformat(), "source": "cal.com"},
            ))
            return _row_to_meeting(row)

    def claim_booking(self, prospect_id: str, reply_id: str) -> bool:
        """Serialize Calendar requests before calling the provider, across workers.

        Never expire an ambiguous external write on a timer. A crash after
        provider acceptance requires checking the provider event before release.
        """
        with self._holder.conn() as c:
            insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
            stmt = insert(booking_claims_table).values(
                prospect_id=prospect_id, reply_id=reply_id, created_at=datetime.now(timezone.utc),
            ).on_conflict_do_nothing(index_elements=["prospect_id"])
            return c.scalar(stmt.returning(booking_claims_table.c.prospect_id)) is not None

    def release_booking(self, prospect_id: str) -> None:
        with self._holder.conn() as c:
            c.execute(booking_claims_table.delete().where(booking_claims_table.c.prospect_id == prospect_id))

    def book_meeting_once(self, meeting: Meeting) -> tuple[Meeting, bool]:
        """Deduplicate a replay in UTC without changing older rows or requiring a destructive migration."""
        with self._campaign_write(meeting.engagement_id) as (c, _):
            existing = c.execute(select(meetings_table).where(
                meetings_table.c.engagement_id == meeting.engagement_id,
                meetings_table.c.prospect_id == meeting.prospect_id,
                meetings_table.c.scheduled_for == meeting.scheduled_for,
            ).order_by(meetings_table.c.booked_at).limit(1)).first()
            if existing:
                return _row_to_meeting(existing), False
            c.execute(meetings_table.insert().values(**self._meeting_values(meeting)))
            return meeting, True

    @staticmethod
    def _meeting_values(meeting: Meeting) -> dict[str, Any]:
        return {
            "id": meeting.id, "engagement_id": meeting.engagement_id,
            "prospect_id": meeting.prospect_id, "reply_id": meeting.reply_id,
            "scheduled_for": meeting.scheduled_for, "status": meeting.status,
            "booked_at": meeting.booked_at, "notes": meeting.notes,
        }

    def save_meeting(self, meeting: Meeting) -> None:
        values = self._meeting_values(meeting)
        with self._holder.conn() as c:
            existing = c.execute(select(meetings_table.c.id).where(meetings_table.c.id == meeting.id)).first()
            if existing:
                c.execute(meetings_table.update().where(meetings_table.c.id == meeting.id).values(**values))
            else:
                c.execute(meetings_table.insert().values(**values))

    def get_meeting(self, meeting_id: str) -> Optional[Meeting]:
        with self._holder.conn() as c:
            row = c.execute(select(meetings_table).where(meetings_table.c.id == meeting_id)).first()
            return _row_to_meeting(row) if row else None

    def meeting_counts(self, engagement_id: str) -> dict[str, int]:
        stmt = (select(meetings_table.c.status, func.count())
                .where(meetings_table.c.engagement_id == engagement_id).group_by(meetings_table.c.status))
        with self._holder.conn() as c:
            return {status: count for status, count in c.execute(stmt)}

    def list_meetings(
        self, engagement_id: str, *, status: Optional[str] = None, limit: int = 100,
    ) -> Iterable[Meeting]:
        stmt = select(meetings_table).where(meetings_table.c.engagement_id == engagement_id)
        if status is not None:
            stmt = stmt.where(meetings_table.c.status == status)
        stmt = stmt.order_by(meetings_table.c.scheduled_for.desc()).limit(limit)
        with self._holder.conn() as c:
            return [_row_to_meeting(r) for r in c.execute(stmt).all()]

    def upsert_prospect(self, prospect: Prospect, *, tenant_id: Optional[str] = None) -> None:
        self.save_prospect(prospect, tenant_id=tenant_id)

    def get_kv(self, key: str) -> Optional[str]:
        with self._holder.conn() as c:
            return c.scalar(select(kv_store.c.value_text).where(kv_store.c.key == key))

    def set_kv(self, key: str, value: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._holder.conn() as c:
            insert = sqlite_insert if c.dialect.name == "sqlite" else pg_insert
            values = {"value_text": str(value), "updated_at": now}
            c.execute(insert(kv_store).values(key=key, **values).on_conflict_do_update(
                index_elements=[kv_store.c.key], set_=values,
            ))



# ─────────────────────────────────────────────────────────────────────────────
# EventSink
# ─────────────────────────────────────────────────────────────────────────────


class SqliteEventSink:
    """Append-only event log."""

    def __init__(self, holder: _EngineHolder) -> None:
        self._holder = holder

    def emit(self, event: Event) -> None:
        with self._holder.conn() as c:
            c.execute(
                events_table.insert().values(
                    id=event.id,
                    kind=event.kind.value,
                    engagement_id=event.engagement_id,
                    agent_id=event.agent_id,
                    job_id=event.job_id,
                    prospect_id=event.prospect_id,
                    payload=dict(event.payload),
                    occurred_at=event.occurred_at,
                )
            )

    def delivery_events_since(self, since: datetime, mailbox_id: str):
        delivery_kinds = [EventKind.EMAIL_SENT.value, EventKind.EMAIL_BOUNCED.value, EventKind.EMAIL_SPAM_COMPLAINT.value]
        mailbox = events_table.c.payload["mailbox_id"].as_string()
        stmt = select(events_table).where(
            events_table.c.occurred_at >= since, events_table.c.kind.in_(delivery_kinds),
            (mailbox == mailbox_id) | mailbox.is_(None),
        )
        with self._holder.conn() as c:
            return [_row_to_event(row) for row in c.execute(stmt)]

    def list_recent(
        self,
        *,
        engagement_id: Optional[str] = None,
        kind: Optional[str] = None,
        limit: int = 100,
    ) -> Iterable[Event]:
        stmt = select(events_table)
        if engagement_id is not None:
            stmt = stmt.where(events_table.c.engagement_id == engagement_id)
        if kind is not None:
            stmt = stmt.where(events_table.c.kind == kind)
        stmt = stmt.order_by(events_table.c.occurred_at.desc()).limit(limit)
        with self._holder.conn() as c:
            return [_row_to_event(r) for r in c.execute(stmt).all()]


# ─────────────────────────────────────────────────────────────────────────────
# CostLedger
# ─────────────────────────────────────────────────────────────────────────────


class SqliteCostLedger:
    """Per-engagement cost tracking + budget enforcement."""

    def __init__(self, holder: _EngineHolder) -> None:
        self._holder = holder

    def hold_cost(self, engagement_id: str, key: str, *, estimated_micro_usd: int = 10_000) -> bool:
        return SqliteStore(self._holder).hold_cost(engagement_id, key, estimated_micro_usd=estimated_micro_usd)

    def release_cost(self, key: str) -> None:
        SqliteStore(self._holder).release_cost(key)

    def debit(self, entry: CostEntry) -> None:
        with self._holder.conn() as c:
            c.execute(
                cost_entries_table.insert().values(
                    id=entry.id,
                    engagement_id=entry.engagement_id,
                    job_id=entry.job_id,
                    category=entry.category,
                    amount_cents=entry.amount_cents,
                    metadata_json=dict(entry.metadata or {}),
                    occurred_at=entry.occurred_at,
                )
            )

            c.execute(cost_holds_table.delete().where(cost_holds_table.c.key == entry.id))

    def cost_by_category(self, engagement_id: str) -> dict[str, int]:
        stmt = select(cost_entries_table.c.category, func.sum(_entry_micro_usd())).where(
            cost_entries_table.c.engagement_id == engagement_id,
        ).group_by(cost_entries_table.c.category)
        with self._holder.conn() as c:
            measured = {category: int(total) for category, total in c.execute(stmt)}
        # Allocate the fractional cent(s) to the largest remainders so category
        # amounts reconcile to the statement rather than rounding every call up.
        cents = {k: v // 10_000 for k, v in measured.items()}
        delta = _cents(sum(measured.values())) - sum(cents.values())
        for k in sorted(measured, key=lambda key: (-(measured[key] % 10_000), key))[:delta]:
            cents[k] += 1
        return cents

    def total_micro_usd(self, engagement_id: str, *, category: Optional[str] = None,
                        since: Optional[datetime] = None) -> int:
        stmt = select(func.coalesce(func.sum(_entry_micro_usd()), 0)).where(
            cost_entries_table.c.engagement_id == engagement_id,
        )
        if category is not None:
            stmt = stmt.where(cost_entries_table.c.category == category)
        if since is not None:
            stmt = stmt.where(cost_entries_table.c.occurred_at >= since)
        with self._holder.conn() as c:
            return int(c.scalar(stmt))

    def total_spent_cents(self, engagement_id: str, *, category: Optional[str] = None) -> int:
        return _cents(self.total_micro_usd(engagement_id, category=category))

    def monthly_spent_cents(self, engagement_id: str) -> int:
        start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return _cents(self.total_micro_usd(engagement_id, since=start))

    def remaining_budget_cents(self, engagement_id: str) -> Optional[int]:
        with self._holder.conn() as c:
            budget = c.scalar(select(engagements_table.c.monthly_budget_cents).where(
                engagements_table.c.id == engagement_id,
            ))
            if budget is None:
                return None
            used = SqliteStore._budget_used_micro_usd(c, engagement_id, datetime.now(timezone.utc))
        return max(0, budget - _cents(used))

    def list_recent(
        self,
        engagement_id: str,
        *,
        limit: int = 100,
    ) -> Iterable[CostEntry]:
        stmt = (
            select(cost_entries_table)
            .where(cost_entries_table.c.engagement_id == engagement_id)
            .order_by(cost_entries_table.c.occurred_at.desc())
            .limit(limit)
        )
        with self._holder.conn() as c:
            return [_row_to_cost(r) for r in c.execute(stmt).all()]
