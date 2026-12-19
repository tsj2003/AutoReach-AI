"""Celery task shims for tenant-scoped agent execution."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from engine.runtime.context import ExecutionResult, TenantContext
from engine.worker import celery_app


@celery_app.task(name="engine.tasks.dispatch_agent_task")
def dispatch_agent_task(
    task_name: str,
    payload: dict[str, Any],
    tenant_context: dict[str, Any],
) -> dict[str, Any]:
    """Execute a dispatched agent task."""
    started = time.perf_counter()
    context = TenantContext.model_validate(tenant_context)

    if task_name in {"email_send", "email.send"}:
        result = asyncio.run(
            dispatch_email_send_task(
                payload=dict(payload),
                context=context,
                started=started,
            )
        )
        return result.model_dump()

    result = ExecutionResult(
        success=True,
        output={
            "task_name": task_name,
            "payload": dict(payload),
            "tenant_id": context.tenant_id,
            "campaign_id": context.campaign_id,
        },
        duration_ms=max((time.perf_counter() - started) * 1000.0, 0.001),
    )
    return result.model_dump()


async def dispatch_email_send_task(
    *,
    payload: dict[str, Any],
    context: TenantContext,
    started: float | None = None,
) -> ExecutionResult:
    """A task carries an ID. The stored approval supplies the exact approved content."""
    from engine.signals.feature_flags import is_engine_paused
    from engine.worker.celery_app import _build_runtime

    started = started if started is not None else time.perf_counter()
    job_id = payload.get("job_id")
    output = {"task_name": "email_send", "tenant_id": context.tenant_id,
              "campaign_id": context.campaign_id, "sent": False}

    def finish(error: str | None = None):
        return ExecutionResult(
            success=output["sent"], error=error, output=output,
            duration_ms=max((time.perf_counter() - started) * 1000.0, 0.001),
        )

    if is_engine_paused():
        return finish("Sending is paused.")
    if not isinstance(job_id, str) or not job_id or not context.tenant_id or not context.campaign_id:
        return finish("A stored, approved email job is required.")

    def execute():
        runtime, store, *_ = _build_runtime()
        if not runtime.execute_approved_email(
            job_id, tenant_id=context.tenant_id, engagement_id=context.campaign_id,
        ):
            return None
        return store.get_job(job_id)

    # The smart adapter is synchronous and creates its own event loop.
    job = await asyncio.to_thread(execute)
    if job is None:
        return finish("Email job is unavailable, unapproved or not due.")
    sent = job.state == "succeeded" and job.result.get("sent") is True and not job.result.get("dry_run")
    output.update(job_id=job_id, sent=sent, state=job.state, mailbox_id=job.result.get("mailbox_id"),
                  dry_run=bool(job.result.get("dry_run")))
    if output["dry_run"]:
        return finish("Preview only. No email was sent.")
    return finish(None if sent else job.last_error or "Delivery not confirmed.")
