"""
EngineRuntime: the main orchestrator.

Responsibilities
----------------
1. **Plan**: ask each active Agent for new Jobs; persist them.
2. **Dispatch**: pick due Jobs, transition them through the state machine,
   and hand off to the matching Adapter.
3. **Execute**: call Adapter.execute(); apply success / failure semantics.
4. **Retry**: on retryable failures, schedule another attempt with backoff.
5. **Record**: emit Events at every meaningful boundary.

This is intentionally a pull-based loop, not an event-driven framework.
A pull loop is trivially restartable: kill the process mid-run, restart,
and the runtime resumes from whatever state the DB has. That's the
single most important property for a system that runs unattended.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from engine.core.protocols import (
    AgentRunner,
    CostLedger,
    EventSink,
    Store,
)
from engine.core.state import JobState, JobStateMachine
from engine.core.types import Agent, Event, EventKind, Job, JobKind
from engine.runtime.context import (
    ExecutionResult,
    LocalWorkerContext,
    TenantContext,
    WorkerExecutionContext,
)
from engine.runtime.contexts import DefaultAdapterContext, DefaultAgentContext
from engine.runtime.registry import AdapterRegistry
from engine.runtime.results import AdapterResultData

logger = logging.getLogger(__name__)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AgentEngineRuntime:
    """Tenant-scoped async runtime for the new worker execution architecture."""

    def __init__(self, *, execution_context: Optional[WorkerExecutionContext] = None) -> None:
        self._execution_context = execution_context or LocalWorkerContext()

    async def tick_campaign(
        self,
        *,
        tenant_context: TenantContext,
        engagement_id: str,
    ) -> ExecutionResult:
        """Run one campaign-scoped agent tick without touching global state."""
        try:
            result = await self._execution_context.execute_task(
                task_name="campaign_tick",
                payload={"engagement_id": engagement_id},
                context=tenant_context,
            )
        except Exception as exc:
            message = str(exc)
            await self._log_tenant_error(tenant_context.tenant_id, message)
            return ExecutionResult(success=False, error=message)

        if result.success:
            output = result.output if isinstance(result.output, dict) else {"result": result.output}
            await self._queue_to_outbox(
                tenant_context,
                output,
                result.trace_id,
            )
        else:
            await self._log_tenant_error(
                tenant_context.tenant_id,
                result.error or "unknown execution failure",
            )
        return result

    async def _queue_to_outbox(
        self,
        tenant_context: TenantContext,
        output: dict[str, Any],
        trace_id: Optional[str],
    ) -> None:
        """Hook for persisting successful agent output into the outbox."""

    async def _log_tenant_error(self, tenant_id: str, error: str) -> None:
        """Hook for tenant-scoped failure logging."""
        logger.warning("tenant task failed tenant_id=%s error=%s", tenant_id, error)


class EngineRuntime:
    """
    The orchestrator. Wire it up once with stores + adapters + agent runners,
    then call `tick()` (or `run_once()`) repeatedly.

    `tick()` is one cycle: plan + dispatch one batch.
    `run_once()` runs `tick()` until no due jobs remain (single-shot drain).
    """

    def __init__(
        self,
        *,
        store: Store,
        events: EventSink,
        ledger: CostLedger,
        adapters: AdapterRegistry,
        agent_runners: dict[str, AgentRunner],
        require_tenant_scope: bool = False,
        require_email_approval: bool = False,
    ) -> None:
        self._store = store
        self._events = events
        self._ledger = ledger
        self._adapters = adapters
        # Map of runner_kind -> AgentRunner instance
        self._agent_runners = agent_runners
        # When True (multi-tenant SaaS contexts: cockpit web app + worker), an
        # unscoped plan/execute is refused unless explicitly opted into with
        # allow_all_tenants=True. Left False for the single-operator CLI and
        # tests, where processing the whole (single-tenant) store is intended.
        self._require_tenant_scope = require_tenant_scope
        self._require_email_approval = require_email_approval

    # ───────────────────── Public API ─────────────────────

    def plan_for_agent(self, agent: Agent) -> int:
        """Ask the runner to plan; persist any new jobs. Returns count."""
        runner = self._agent_runners.get(agent.runner_kind)
        if runner is None:
            logger.warning(
                "no runner registered for kind=%s; agent=%s skipped",
                agent.runner_kind,
                agent.id,
            )
            return 0

        ctx = DefaultAgentContext(self._store, self._events)
        proposed = list(runner.plan(agent, context=ctx))
        new_count = 0
        for job in proposed:
            # Hosted campaigns promise review on every send, even after the legacy ramp.
            if self._require_email_approval and job.kind == JobKind.EMAIL_SEND:
                job.requires_approval = True
            if not self._store.create_job_once(job):
                continue
            self._emit(
                EventKind.JOB_CREATED,
                engagement_id=job.engagement_id,
                agent_id=job.agent_id,
                job_id=job.id,
                prospect_id=job.prospect_id,
                payload={"kind": job.kind.value, "requires_approval": job.requires_approval},
            )
            new_count += 1
        return new_count

    def _ensure_scope(
        self,
        *,
        tenant_id: Optional[str],
        engagement_id: Optional[str],
        allow_all_tenants: bool,
    ) -> None:
        """Refuse an accidental cross-tenant sweep in a tenant-scoped runtime."""
        if (
            self._require_tenant_scope
            and tenant_id is None
            and engagement_id is None
            and not allow_all_tenants
        ):
            raise ValueError(
                "refusing unscoped all-tenant execution in a tenant-scoped runtime; "
                "pass tenant_id/engagement_id, or allow_all_tenants=True for a "
                "deliberate system-wide sweep (e.g. the beat scheduler)."
            )

    def plan_all(
        self,
        *,
        tenant_id: Optional[str] = None,
        engagement_id: Optional[str] = None,
        allow_all_tenants: bool = False,
    ) -> int:
        """
        Run plan() for active agents in the requested scope.

        Passing `tenant_id` and/or `engagement_id` is the SaaS-safe path. An
        unscoped call sweeps every tenant; in a tenant-scoped runtime that is
        refused unless `allow_all_tenants=True` is passed explicitly (the beat
        scheduler is the one legitimate system-wide caller).
        """
        self._ensure_scope(
            tenant_id=tenant_id,
            engagement_id=engagement_id,
            allow_all_tenants=allow_all_tenants,
        )
        total = 0
        if engagement_id is not None:
            engagement = self._store.get_engagement(engagement_id, tenant_id=tenant_id)
            engagements = [engagement] if engagement is not None and engagement.status == "active" else []
        else:
            engagements = self._store.list_engagements(status="active", tenant_id=tenant_id)

        for engagement in engagements:
            for agent in self._store.list_agents(engagement.id):
                if agent.status != "active":
                    continue
                total += self.plan_for_agent(agent)
        return total

    def execute_due_jobs(
        self,
        *,
        limit: int = 50,
        tenant_id: Optional[str] = None,
        engagement_id: Optional[str] = None,
        allow_all_tenants: bool = False,
    ) -> int:
        """Pick due jobs and execute them. Returns count of jobs executed."""
        self._ensure_scope(
            tenant_id=tenant_id,
            engagement_id=engagement_id,
            allow_all_tenants=allow_all_tenants,
        )
        executed = 0
        for job in list(
            self._store.list_due_jobs(
                limit=limit,
                tenant_id=tenant_id,
                engagement_id=engagement_id,
            )
        ):
            try:
                if not self._execute_one(job):
                    continue
            except Exception:
                logger.exception("unexpected error executing job %s", job.id)
                # Don't let a single bad job stop the loop.
                continue
            executed += 1
        return executed

    def tick(
        self,
        *,
        tenant_id: Optional[str] = None,
        engagement_id: Optional[str] = None,
        allow_all_tenants: bool = False,
    ) -> dict[str, int]:
        """One full cycle: plan + execute one batch."""
        self.reconcile_stale_deliveries(
            tenant_id=tenant_id, engagement_id=engagement_id, allow_all_tenants=allow_all_tenants,
        )
        planned = self.plan_all(
            tenant_id=tenant_id,
            engagement_id=engagement_id,
            allow_all_tenants=allow_all_tenants,
        )
        executed = self.execute_due_jobs(
            tenant_id=tenant_id,
            engagement_id=engagement_id,
            allow_all_tenants=allow_all_tenants,
        )
        return {"planned": planned, "executed": executed}

    def run_once(
        self,
        *,
        max_iters: int = 50,
        tenant_id: Optional[str] = None,
        engagement_id: Optional[str] = None,
        allow_all_tenants: bool = False,
    ) -> dict[str, int]:
        """
        Drain: keep ticking until no jobs are executed in a tick.
        Bounded by max_iters as a safety against infinite planning loops.
        """
        totals = {"planned": 0, "executed": 0, "iterations": 0}
        for _ in range(max_iters):
            r = self.tick(
                tenant_id=tenant_id,
                engagement_id=engagement_id,
                allow_all_tenants=allow_all_tenants,
            )
            totals["planned"] += r["planned"]
            totals["executed"] += r["executed"]
            totals["iterations"] += 1
            if r["executed"] == 0 and r["planned"] == 0:
                break
        return totals

    def execute_approved_email(self, job_id: str, *, tenant_id: str, engagement_id: str) -> bool:
        """Execute only the stored, due, approved revision of a queued email."""
        job = self._store.get_job(job_id)
        now = _utcnow()
        if (not job or job.kind != JobKind.EMAIL_SEND or job.state != JobState.APPROVED.value
                or not self._job_in_scope(job, tenant_id=tenant_id, engagement_id=engagement_id)
                or job.payload.get("copilot_approved") is not True
                or (job.not_before and job.not_before > now) or (job.scheduled_for and job.scheduled_for > now)):
            return False
        return self._execute_one(job)

    def approve_job(
        self,
        job_id: str,
        *,
        tenant_id: Optional[str] = None,
        engagement_id: Optional[str] = None,
    ) -> bool:
        """HITL gate: move a job from awaiting_approval to approved."""
        job = self._store.get_job(job_id)
        if job is None or job.state != JobState.AWAITING_APPROVAL.value:
            return False
        if not self._job_in_scope(job, tenant_id=tenant_id, engagement_id=engagement_id):
            return False
        payload = dict(job.payload or {})
        from engine.adapters.email_merge import copy_quality_error, merge_email_copy

        rendered_subject, rendered_body, rendered_html = merge_email_copy(payload)
        payload["subject"] = rendered_subject
        payload["body_text"] = rendered_body
        if rendered_html:
            payload["body_html"] = rendered_html
        quality_error = copy_quality_error(payload)
        if quality_error:
            payload["copy_quality_error"] = quality_error
            job.payload = payload
            job.last_error = quality_error
            return self._store.update_job_if_current(job, previous=JobState.AWAITING_APPROVAL.value)
        payload.pop("copy_quality_error", None)
        job.state = JobStateMachine.transition(job.state, JobState.APPROVED).value
        payload["copilot_approved"] = True
        payload["score_gate"] = False
        job.payload = payload
        job.last_error = None
        if not self._store.update_job_if_current(job, previous=JobState.AWAITING_APPROVAL.value, active=True):
            return False
        self._emit(
            EventKind.JOB_APPROVED,
            engagement_id=job.engagement_id,
            agent_id=job.agent_id,
            job_id=job.id,
            prospect_id=job.prospect_id,
        )
        # Copilot Approve is the send instruction. Do not wait for beat —
        # mailbox dispatch runs now via GmailMailer / SmartRoutedEmailAdapter.
        try:
            self._execute_one(job)
        except Exception:
            logger.exception("copilot approve execute failed job=%s", job_id)
        return True

    def reject_job(
        self,
        job_id: str,
        *,
        reason: str = "",
        tenant_id: Optional[str] = None,
        engagement_id: Optional[str] = None,
    ) -> bool:
        """HITL gate: terminally reject a job awaiting approval."""
        job = self._store.get_job(job_id)
        if job is None or job.state != JobState.AWAITING_APPROVAL.value:
            return False
        if not self._job_in_scope(job, tenant_id=tenant_id, engagement_id=engagement_id):
            return False
        job.state = JobStateMachine.transition(job.state, JobState.REJECTED).value
        job.last_error = reason or "rejected by operator"
        if not self._store.update_job_if_current(job, previous=JobState.AWAITING_APPROVAL.value):
            return False
        self._emit(
            EventKind.JOB_REJECTED,
            engagement_id=job.engagement_id,
            agent_id=job.agent_id,
            job_id=job.id,
            prospect_id=job.prospect_id,
            payload={"reason": reason},
        )
        return True

    def snooze_job(
        self,
        job_id: str,
        *,
        until: datetime,
        tenant_id: Optional[str] = None,
        engagement_id: Optional[str] = None,
    ) -> bool:
        """Defer a job awaiting approval until `until` (keeps it in the queue,
        marked snoozed). The Actions list hides snoozed jobs until then."""
        job = self._store.get_job(job_id)
        if job is None or job.state != JobState.AWAITING_APPROVAL.value:
            return False
        if not self._job_in_scope(job, tenant_id=tenant_id, engagement_id=engagement_id):
            return False
        payload = dict(job.payload or {})
        payload["snoozed_until"] = until.isoformat()
        job.payload = payload
        job.scheduled_for = until
        return self._store.update_job_if_current(job, previous=JobState.AWAITING_APPROVAL.value)

    # ───────────────────── Internals ─────────────────────

    def _job_in_scope(
        self,
        job: Job,
        *,
        tenant_id: Optional[str],
        engagement_id: Optional[str],
    ) -> bool:
        if engagement_id is not None and job.engagement_id != engagement_id:
            return False
        if tenant_id is not None:
            return self._store.get_engagement(job.engagement_id, tenant_id=tenant_id) is not None
        return True

    def _execute_one(self, job: Job) -> bool:
        """Only a worker that claims this revision may emit an event or call the adapter."""
        previous = job.state
        if previous not in (JobState.PENDING.value, JobState.APPROVED.value):
            return False
        if self._require_email_approval and job.kind == JobKind.EMAIL_SEND:
            job.requires_approval = True
        # Phase one does not invoke the LinkedIn adapter. Fail closed so a
        # leftover linkedin.action job cannot be marked sent.
        if job.kind == JobKind.LINKEDIN_ACTION and job.state in (
            JobState.PENDING.value,
            JobState.APPROVED.value,
        ):
            job.state = JobStateMachine.transition(previous, JobState.RUNNING).value
            job.attempt += 1
            if not self._store.update_job_if_current(job, previous=previous):
                return False
            self._fail_job(
                job,
                error="LinkedIn outreach is paused for phase one. Add an email step. Nothing was sent.",
                retryable=False,
            )
            return True

        # 1. HITL gate — if the job needs approval and is still pending, park it.
        if job.requires_approval and job.state == JobState.PENDING.value:
            job.state = JobStateMachine.transition(
                job.state, JobState.AWAITING_APPROVAL
            ).value
            if not self._store.update_job_if_current(job, previous=previous, active=True):
                return False
            self._emit(
                EventKind.JOB_AWAITING_APPROVAL,
                engagement_id=job.engagement_id,
                agent_id=job.agent_id,
                job_id=job.id,
                prospect_id=job.prospect_id,
            )
            return True

        # Claim before touching the adapter. A pause that wins the race prevents dispatch.
        job.state = JobStateMachine.transition(previous, JobState.RUNNING).value
        job.attempt += 1
        if not self._store.update_job_if_current(job, previous=previous, active=True):
            return False
        if job.kind == JobKind.EMAIL_SEND and job.prospect_id:
            prospect = self._store.get_prospect(job.prospect_id)
            from engine.services.inbound import deferred
            if (not prospect or prospect.status not in {"new", "contacted", "sent"}
                    or deferred(prospect.raw)
                    or self._store.address_suppressed(job.engagement_id, prospect.email or "")):
                self._fail_job(job, error="Contact is no longer eligible for outreach.", retryable=False)
                return True
        adapter = self._adapters.find(job)
        if adapter is None:
            self._fail_job(job, error=f"no adapter handles job kind={job.kind.value}", retryable=False)
            return True
        self._emit(
            EventKind.JOB_STARTED,
            engagement_id=job.engagement_id,
            agent_id=job.agent_id,
            job_id=job.id,
            prospect_id=job.prospect_id,
            payload={"adapter": adapter.name, "attempt": job.attempt},
        )

        # 4. Execute.
        ctx = DefaultAdapterContext(self._store, self._events, self._ledger)
        try:
            result = adapter.execute(job, context=ctx)
        except Exception as exc:  # adapter blew up — treat as retryable
            logger.exception("adapter %s raised on job %s", adapter.name, job.id)
            result = AdapterResultData.fail(
                error=f"adapter exception: {exc}",
                retryable=True,
            )

        # 5. Apply result.
        if result.succeeded:
            self._succeed_job(job, output=dict(result.output))
        elif result.output.get("delivery_unknown"):
            self._hold_unknown_delivery(job)
        elif result.output.get("policy_blocked") and job.requires_approval:
            # A cap or a failed check is not a permanent failure. Keep the
            # draft visible and require another explicit approval.
            job.state = JobStateMachine.transition(job.state, JobState.AWAITING_APPROVAL).value
            job.last_error = result.error
            job.result = dict(result.output)
            job.payload = {**job.payload, "copilot_approved": False}
            if not self._store.update_job_if_current(job, previous=JobState.RUNNING.value):
                return False
            self._emit(EventKind.JOB_AWAITING_APPROVAL, engagement_id=job.engagement_id,
                       job_id=job.id, prospect_id=job.prospect_id, payload={"policy_blocked": True})
        else:
            self._fail_job(
                job,
                error=result.error or "unknown error",
                retryable=bool(result.retryable),
                output=dict(result.output),
            )
        return True

    def _hold_unknown_delivery(self, job: Job) -> bool:
        """Do not resend after an unacknowledged external write."""
        return self._store.mark_delivery_unknown(job)

    def reconcile_stale_deliveries(
        self, *, tenant_id: Optional[str] = None, engagement_id: Optional[str] = None,
        allow_all_tenants: bool = False, older_than: timedelta = timedelta(minutes=15),
    ) -> int:
        """Surface interrupted sends for manual reconciliation. Never retry them automatically."""
        self._ensure_scope(tenant_id=tenant_id, engagement_id=engagement_id, allow_all_tenants=allow_all_tenants)
        cutoff = _utcnow() - older_than
        return sum(self._hold_unknown_delivery(job) for job in self._store.interrupted_deliveries(
            cutoff, tenant_id=tenant_id, engagement_id=engagement_id,
        ))

    def _succeed_job(self, job: Job, *, output: dict) -> None:
        job.state = JobStateMachine.transition(job.state, JobState.SUCCEEDED).value
        job.result = output
        job.last_error = None
        if not self._store.update_job_if_current(job, previous=JobState.RUNNING.value):
            return
        self._emit(
            EventKind.JOB_SUCCEEDED,
            engagement_id=job.engagement_id,
            agent_id=job.agent_id,
            job_id=job.id,
            prospect_id=job.prospect_id,
            payload={"output_keys": sorted(output.keys())},
        )
        # Advance the prospect to 'contacted' after a successful email send,
        # so multi-step sequence planning treats them as mid-sequence (not new).
        # Only advance a 'new' prospect — never override replied/booked/unsubscribed.
        if job.kind == JobKind.EMAIL_SEND and job.prospect_id and output.get("sent") is True and not output.get("dry_run"):
            self._advance_prospect_to_contacted(job.prospect_id)

    def _advance_prospect_to_contacted(self, prospect_id: str) -> None:
        prospect = self._store.get_prospect(prospect_id)
        if prospect is None or prospect.status != "new":
            return
        from engine.core.types import Prospect
        self._store.save_prospect(Prospect(
            id=prospect.id, engagement_id=prospect.engagement_id, email=prospect.email,
            full_name=prospect.full_name, company=prospect.company, title=prospect.title,
            raw=prospect.raw, research=prospect.research, status="contacted",
            created_at=prospect.created_at,
        ))

    def _fail_job(
        self,
        job: Job,
        *,
        error: str,
        retryable: bool,
        output: Optional[dict] = None,
    ) -> None:
        # If the job hasn't been transitioned to RUNNING yet (early failure
        # path: no adapter), we go pending → failed via a synthetic detour.
        if job.state == JobState.PENDING.value:
            # Force into running so the legal pending → running → failed path
            # holds; this also bumps the attempt counter consistently.
            job.state = JobStateMachine.transition(job.state, JobState.RUNNING).value
            job.attempt += 1

        job.state = JobStateMachine.transition(job.state, JobState.FAILED).value
        job.last_error = error
        if output is not None:
            job.result = output
        if not self._store.update_job_if_current(job, previous=JobState.RUNNING.value):
            return
        self._emit(
            EventKind.JOB_FAILED,
            engagement_id=job.engagement_id,
            agent_id=job.agent_id,
            job_id=job.id,
            prospect_id=job.prospect_id,
            payload={"error": error[:500], "retryable": retryable, "attempt": job.attempt},
        )

        if retryable and job.attempt < job.max_attempts:
            # Schedule a retry with simple exponential backoff (60s * 2^attempt).
            delay = 60 * (2 ** (job.attempt - 1))
            job.state = JobStateMachine.transition(
                job.state, JobState.RETRY_SCHEDULED
            ).value
            job.scheduled_for = _utcnow() + timedelta(seconds=delay)
            self._store.save_job(job)
            self._emit(
                EventKind.JOB_RETRY_SCHEDULED,
                engagement_id=job.engagement_id,
                agent_id=job.agent_id,
                job_id=job.id,
                prospect_id=job.prospect_id,
                payload={"delay_seconds": delay, "next_attempt": job.attempt + 1},
            )
            # Move retry_scheduled → pending so the next tick picks it up.
            job.state = JobStateMachine.transition(
                job.state, JobState.PENDING
            ).value
            self._store.save_job(job)
        else:
            # Either non-retryable or out of attempts: dead-letter.
            job.state = JobStateMachine.transition(
                job.state, JobState.DEAD_LETTERED
            ).value
            self._store.save_job(job)
            self._emit(
                EventKind.JOB_DEAD_LETTERED,
                engagement_id=job.engagement_id,
                agent_id=job.agent_id,
                job_id=job.id,
                prospect_id=job.prospect_id,
                payload={"final_error": error[:500], "attempts": job.attempt},
            )

    def _emit(
        self,
        kind: EventKind,
        *,
        engagement_id: Optional[str],
        agent_id: Optional[str] = None,
        job_id: Optional[str] = None,
        prospect_id: Optional[str] = None,
        payload: Optional[dict] = None,
    ) -> None:
        self._events.emit(
            Event(
                id=_new_id("ev"),
                kind=kind,
                engagement_id=engagement_id,
                agent_id=agent_id,
                job_id=job_id,
                prospect_id=prospect_id,
                payload=payload or {},
            )
        )
