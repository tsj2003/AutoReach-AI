"""
Celery application for distributed engine execution (production scale).

Architecture
------------
In dev (no REDIS_URL), the cockpit runs ticks inline — simple, synchronous,
perfect for a single operator. In production (REDIS_URL set), the cockpit
dispatches tick/poll work to Celery so:
    * the web process stays responsive (no long-running sends in the request)
    * work survives web restarts (Redis-backed queue)
    * we scale horizontally (add worker dynos)

Tasks are thin: they rebuild the engine runtime from env config and call the
same EngineRuntime methods the inline path uses. No logic duplication.

Beat schedule:
    * engine.tick_all_active     every 60s — plan + execute due jobs
    * engine.schedule_reply_polls every 60s — opt-in, per-mailbox five minute cooldown
    * engine.reset_daily_caps    daily   — reset mailbox send counters
    * engine.warmup_tick_all     daily   — advance mailbox warmup ramps
"""

from __future__ import annotations

import logging
import os
from threading import Lock
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from celery import Celery
from celery.signals import worker_process_shutdown, worker_shutdown

logger = logging.getLogger(__name__)


def _normalize_redis_url(url: str) -> str:
    """Make managed TLS Redis/Valkey URLs acceptable to Celery/Kombu."""
    if not url.startswith("rediss://"):
        return url

    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.setdefault("ssl_cert_reqs", "CERT_REQUIRED")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


REDIS_URL = _normalize_redis_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))

celery_app = Celery(
    "autoreach_engine",
    broker=REDIS_URL,
    backend=REDIS_URL,
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    broker_connection_retry_on_startup=True,
    worker_prefetch_multiplier=1,
    result_expires=86_400,
    task_routes={
        "engine.tick_engagement": {"queue": "engine"},
        "engine.poll_replies": {"queue": "engine"},
        "engine.schedule_reply_polls": {"queue": "engine"},
        "engine.check_hiring_watches": {"queue": "maintenance"},
        "engine.intent_ingest_campaign": {"queue": "engine"},
        "engine.discover_campaign_people": {"queue": "engine"},
        "engine.tasks.dispatch_agent_task": {"queue": "standard-agents"},
        "engine.tick_all_active": {"queue": "engine"},
        "engine.reset_daily_caps": {"queue": "maintenance"},
        "engine.warmup_tick_all": {"queue": "maintenance"},
        "engine.ingest_active_signal_connectors": {"queue": "engine"},
    },
    beat_schedule={
        "tick-all-active": {
            "task": "engine.tick_all_active",
            "schedule": 60.0,
        },
        "schedule-reply-polls": {
            "task": "engine.schedule_reply_polls",
            "schedule": 60.0,
            "options": {"expires": 55},
        },
        "check-hiring-watches": {
            "task": "engine.check_hiring_watches",
            "schedule": 60.0,
            "options": {"expires": 55},
        },
        "reset-daily-caps": {
            "task": "engine.reset_daily_caps",
            "schedule": 86_400.0,
        },
        "warmup-tick-all": {
            "task": "engine.warmup_tick_all",
            "schedule": 86_400.0,
        },
        "ingest-signal-connectors": {
            "task": "engine.ingest_active_signal_connectors",
            "schedule": 900.0,
        },
    },
)


# The Celery parent must never open connections or start a span processor for
# each task. Share the engine in a child, never a transaction or task state.
_resource_lock = Lock()
_storage = None
_telemetry_pid = None


def _after_fork() -> None:
    # A lock held by another parent thread cannot be released in the child.
    global _resource_lock
    _resource_lock = Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)


def _dispose_storage(pid: int) -> None:
    global _storage
    if _storage is not None:
        owner, _, (store, _, _) = _storage
        _storage = None
        # Inherited sockets belong to the parent. Never issue a close on them.
        store._holder.engine.dispose(close=owner == pid)


@worker_process_shutdown.connect
@worker_shutdown.connect
def _close_worker_storage(**kwargs) -> None:
    with _resource_lock:
        _dispose_storage(os.getpid())


def _worker_storage(db_url: str):
    global _storage, _telemetry_pid
    from engine import open_storage
    from engine.telemetry.provider import setup_phoenix_telemetry_from_env

    with _resource_lock:
        pid = os.getpid()
        if _telemetry_pid != pid:
            setup_phoenix_telemetry_from_env()
            _telemetry_pid = pid
        if _storage is not None and _storage[:2] == (pid, db_url):
            return _storage[2]
        _dispose_storage(pid)
        services = open_storage(db_url)
        # Preserve independent in-memory SQLite databases in local runs.
        if db_url.startswith(("postgres://", "postgresql://", "postgresql+")):
            _storage = (pid, db_url, services)
        return services


def _build_runtime():
    """Rebuild task-local adapters and runtime using process-local storage."""
    from engine import (
        AdapterRegistry, ConsoleEmailAdapter, EngineRuntime,
        JsonFileTokenStore, OutboundAgentV1, RealGmailSendAdapter,
    )

    db_url = os.getenv("DATABASE_URL") or os.getenv("AUTOREACH_DB", "sqlite:///autoreach_engine.db")
    store, events, ledger = _worker_storage(db_url)

    # Choose adapter the same way the cockpit does.
    from engine.dispatch.linkedin_adapter import LinkedInVoyagerAdapter

    linkedin_adapter = LinkedInVoyagerAdapter(store=store, events=events, ledger=ledger)
    if os.getenv("AUTOREACH_RUNTIME_SMART_DISPATCH", "").strip().lower() in ("1", "true", "yes", "on"):
        from engine.dispatch import SmartRoutedEmailAdapter

        email_adapter = SmartRoutedEmailAdapter(store=store, events=events, ledger=ledger)
    else:
        token_path = os.getenv("AUTOREACH_GMAIL_TOKEN_PATH")
        sender = os.getenv("AUTOREACH_GMAIL_SENDER", "")
        if token_path and sender:
            email_adapter = RealGmailSendAdapter(
                sender_email=sender,
                token_store=JsonFileTokenStore(token_path=token_path),
                dry_run=os.getenv("AUTOREACH_GMAIL_DRY_RUN", "").lower() in ("1", "true", "yes"),
            )
        else:
            email_adapter = ConsoleEmailAdapter()

    from engine.llm import build_llm_client
    model = build_llm_client()
    runner = OutboundAgentV1(gemini=model if model.has_api_key else None, ledger=ledger)
    runtime = EngineRuntime(
        store=store, events=events, ledger=ledger,
        adapters=AdapterRegistry([linkedin_adapter, email_adapter]),
        agent_runners={OutboundAgentV1.runner_kind: runner},
        # Multi-tenant worker: unscoped sweeps must be explicit (allow_all_tenants).
        require_tenant_scope=True,
        require_email_approval=True,
    )
    return runtime, store, events, ledger


@celery_app.task(name="engine.tick_engagement", bind=True, max_retries=3, default_retry_delay=60)
def tick_engagement(self, engagement_id: str):
    """Run one plan+execute tick for a single engagement."""
    from engine.signals.feature_flags import is_engine_paused
    if is_engine_paused():
        return {"planned": 0, "executed": 0, "paused": True}
    runtime, *_ = _build_runtime()
    try:
        return runtime.tick(engagement_id=engagement_id)
    except Exception as exc:
        logger.exception("tick_engagement failed for %s", engagement_id)
        raise self.retry(exc=exc)


def _scheduled_sync_enabled() -> bool:
    return all(os.getenv(key, "").strip().lower() in {"true", "1", "on", "yes"}
               for key in ("AUTOREACH_REPLY_SYNC_ENABLED", "AUTOREACH_RUNTIME_SMART_DISPATCH"))


@celery_app.task(name="engine.check_hiring_watches")
def check_hiring_watches():
    from engine.signals.feature_flags import is_engine_paused
    if is_engine_paused() or os.getenv("AUTOREACH_HIRING_WATCHES", "").strip().lower() not in {"true", "1", "on", "yes"}:
        return {"state": "disabled"}
    from cockpit.services.hiring_watches import run_one
    db_url = os.getenv("DATABASE_URL") or os.getenv("AUTOREACH_DB", "sqlite:///autoreach_engine.db")
    store, *_ = _worker_storage(db_url)
    return run_one(store)


@celery_app.task(name="engine.schedule_reply_polls")
def schedule_reply_polls():
    """Only opt-in deployments queue background reads of connected Gmail threads."""
    from engine.signals.feature_flags import is_engine_paused
    if is_engine_paused() or not _scheduled_sync_enabled():
        return {"queued": 0, "skipped": "paused or automatic sync disabled"}
    from engine.storage import reply_monitor
    _, store, *_ = _build_runtime()
    store.set_kv(reply_monitor.HEARTBEAT, reply_monitor.now().isoformat())
    queued = 0
    for campaign_id, mailbox_id in store.claim_reply_polls(limit=5):
        version = reply_monitor.generation(store, mailbox_id)
        if not version:
            continue
        poll_replies.apply_async(args=(campaign_id,), kwargs={
            "mailbox_id": mailbox_id, "monitor_version": version,
        }, expires=240)
        queued += 1
    return {"queued": queued, "test_thread": reply_monitor.verify_check(store)}


@celery_app.task(name="engine.poll_replies", bind=True)
def poll_replies(self, engagement_id: str, *, mailbox_id: str | None = None, monitor_version: str | None = None):
    """Run a Gmail reply-detection pass for an engagement."""
    from engine.llm import build_llm_client
    from engine.signals.feature_flags import is_engine_paused
    from engine.adapters.gmail_token_store import JsonFileTokenStore, gmail_credentials_are_sendable
    from engine.adapters.google_scopes import has_campaign_scopes
    from engine.services import GmailReplyDetector, TenantMailboxReplyDetector
    from engine.storage import reply_monitor

    if is_engine_paused() or (mailbox_id and not _scheduled_sync_enabled()):
        return {"skipped": "paused or automatic sync disabled"}
    _, store, events, ledger = _build_runtime()
    if mailbox_id:
        if not monitor_version or reply_monitor.generation(store, mailbox_id) != monitor_version:
            return {"skipped": "no current permission"}
        mailbox = store.get_mailbox(mailbox_id)
        details = (mailbox.credentials_json or {}) if mailbox else {}
        campaign = store.get_engagement(engagement_id, tenant_id=mailbox.tenant_id) if mailbox else None
        if not campaign or campaign.status != "active" or mailbox.provider != "gmail" or mailbox.status not in {"active", "warming"}:
            return {"skipped": "campaign or mailbox needs attention"}
        if (not details.get("refresh_token") or not has_campaign_scopes(details.get("scopes"))
                or not gmail_credentials_are_sendable(details)[0]):
            reply_monitor.record_pass(store, mailbox_id, monitor_version, "reconnect")
            return {"skipped": "reconnect required"}
    from engine.services import OperationsService
    ops = OperationsService(store=store, events=events)

    if os.getenv("AUTOREACH_RUNTIME_SMART_DISPATCH", "").strip().lower() in ("1", "true", "yes", "on"):
        detector = TenantMailboxReplyDetector(
            store=store,
            events=events,
            ledger=ledger,
            ops=ops,
            gemini=None if mailbox_id else build_llm_client(),
        )
        if mailbox_id:
            try:
                result = detector.poll(engagement_id, mailbox_id=mailbox_id, max_prospects=10,
                                       monitor_version=monitor_version)
            except Exception:
                reply_monitor.record_pass(store, mailbox_id, monitor_version, "incomplete")
                return {"errors": 1, "scanned": 0, "reads": 0}
            outcome = ("reconnect" if result.token_invalid else "incomplete" if result.errors
                       else "checked" if result.threads_read else "waiting")
            reply_monitor.record_pass(store, mailbox_id, monitor_version, outcome, result.threads_read,
                                      result.replies_recorded)
            return {"replies_recorded": result.replies_recorded, "scanned": result.prospects_scanned,
                    "reads": result.threads_read, "errors": len(result.errors), "token_invalid": result.token_invalid}
        result = detector.poll(engagement_id)
        return {"replies_recorded": result.replies_recorded, "scanned": result.prospects_scanned}

    token_path = os.getenv("AUTOREACH_GMAIL_TOKEN_PATH")
    sender = os.getenv("AUTOREACH_GMAIL_SENDER", "")
    if not (token_path and sender):
        return {"skipped": "gmail not configured"}

    detector = GmailReplyDetector(
        store=store, events=events, ledger=ledger, ops=ops,
        token_store=JsonFileTokenStore(token_path=token_path),
        sender_email=sender, gemini=build_llm_client(),
    )
    result = detector.poll(engagement_id)
    return {"replies_recorded": result.replies_recorded, "scanned": result.prospects_scanned}


@celery_app.task(name="engine.discover_campaign_people", bind=True, max_retries=2, default_retry_delay=30)
def discover_campaign_people(
    self,
    campaign_id: str,
    tenant_id: str,
    cap: int = 20,
):
    """Fill a campaign with ICP people-search prospects (LinkedIn dorks + optional team pages)."""
    from engine.services.people_discovery import run_campaign_people_discovery

    _, store, *_ = _build_runtime()
    try:
        return run_campaign_people_discovery(
            store,
            tenant_id=tenant_id,
            campaign_id=campaign_id,
            cap=cap,
        )
    except Exception as exc:
        logger.exception("discover_campaign_people failed campaign=%s", campaign_id)
        raise self.retry(exc=exc)


@celery_app.task(name="engine.intent_ingest_campaign", bind=True, max_retries=3, default_retry_delay=60)
def intent_ingest_campaign(
    self,
    *,
    tenant_id: str,
    engagement_id: str,
    duckdb_path: str | None = None,
    hours_back: int | None = None,
):
    """Ingest recent tenant intent signals into campaign prospects."""
    from engine.intent.ingestor import IntentProspectIngestor
    from engine.intent.repository import DuckDBIntentRepository

    _, store, events, _ = _build_runtime()
    resolved_duckdb_path = duckdb_path or os.getenv("AUTOREACH_INTENT_DUCKDB_PATH")
    if not resolved_duckdb_path:
        raise ValueError("AUTOREACH_INTENT_DUCKDB_PATH is required")
    resolved_hours_back = int(hours_back or os.getenv("AUTOREACH_INTENT_HOURS_BACK", "24"))
    repository = DuckDBIntentRepository(db_path=resolved_duckdb_path)
    ingestor = IntentProspectIngestor(store=store, events=events, repository=repository)
    try:
        result = ingestor.ingest_campaign(
            tenant_id=tenant_id,
            engagement_id=engagement_id,
            hours_back=resolved_hours_back,
        )
        return result.model_dump()
    except Exception as exc:
        logger.exception("intent_ingest_campaign failed tenant=%s engagement=%s", tenant_id, engagement_id)
        raise self.retry(exc=exc)


@celery_app.task(name="engine.tick_all_active")
def tick_all_active():
    """Beat task: tick all active engagements (drains due jobs across tenants)."""
    from engine.signals.feature_flags import is_engine_paused

    if is_engine_paused():
        logger.warning("engine.tick_all_active skipped — AUTOREACH_ENGINE_PAUSED=1")
        return {"planned": 0, "executed": 0, "iterations": 0, "paused": True}
    runtime, store, *_ = _build_runtime()
    # The one legitimate system-wide sweep — declared explicitly.
    result = runtime.run_once(max_iters=10, allow_all_tenants=True)
    return result


@celery_app.task(name="engine.reset_daily_caps")
def reset_daily_caps():
    """Beat task: reset per-mailbox daily send counters across all tenants."""
    _, store, _, _ = _build_runtime()
    return {"reset": store.reset_daily_mailbox_counts()}


@celery_app.task(name="engine.warmup_tick_all")
def warmup_tick_all():
    """Beat task: advance mailbox warmup ramps across all tenants."""
    from engine.services.mailbox_health import MailboxHealthMonitor

    _, store, events, _ = _build_runtime()
    mon = MailboxHealthMonitor(store=store, events=events)
    total = 0
    for tid in {mb.tenant_id for mb in store.list_all_mailboxes() if mb.tenant_id}:
        total += mon.warmup_tick(tid)
    return {"advanced": total}


@celery_app.task(name="engine.ingest_active_signal_connectors")
def ingest_active_signal_connectors():
    """Beat task: sync enabled signal connectors per tenant (failures isolated)."""
    from engine.signals.feature_flags import is_signals_enabled
    from engine.signals.repository import SignalRepository
    from engine.signals.service import SignalConnectorService

    if not is_signals_enabled():
        return {"skipped": "AUTOREACH_SIGNALS_ENABLED=0"}

    _, store, events, _ = _build_runtime()
    repo = SignalRepository(store._holder.engine)
    service = SignalConnectorService(repository=repo, store=store, events=events)

    # Celery stores and logs its result. Keep tenant details in the scoped run
    # history and report source failure separately from task completion.
    summary = {
        "tenants_processed": 0, "tenants_failed": 0,
        "sources_synced": 0, "sources_failed": 0,
        "events_inserted": 0, "prospects_created": 0,
    }
    for tenant_id in repo.list_tenant_ids_with_enabled_sources():
        summary["tenants_processed"] += 1
        try:
            results = service.sync_all_enabled(tenant_id=tenant_id)
        except Exception:
            summary["tenants_failed"] += 1
            continue
        for result in results:
            summary["sources_failed" if result.error else "sources_synced"] += 1
            summary["events_inserted"] += result.ingestion.events_inserted
            summary["prospects_created"] += result.prospects_created
    ok = not (summary["sources_failed"] or summary["tenants_failed"])
    if not ok:
        logger.warning("Signal sweep incomplete: sources_failed=%d tenants_failed=%d",
                       summary["sources_failed"], summary["tenants_failed"])
    return {"ok": ok, **summary}
