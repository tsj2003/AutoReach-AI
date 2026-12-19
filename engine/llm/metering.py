"""One accounting path for drafting and reply triage, across web and worker."""

from __future__ import annotations

import secrets
from typing import Callable, Optional, TypeVar

from engine.core.types import CostEntry

T = TypeVar("T")


def metered_draft(
    call: Callable[[], T],
    *,
    ledger,
    engagement_id: str,
    purpose: str,
    job_id: Optional[str] = None,
    key: Optional[str] = None,
    step: Optional[int] = None,
) -> Optional[T]:
    """Reserve one estimated cent, then replace it with provider-reported usage.

    None means no available budget or a concurrent/repeated request. An exception
    after an external call leaves the hold for reconciliation. Pricing is an
    estimate and can differ from the supplier invoice.
    """
    if ledger is None:
        return call()  # Explicit standalone/local engine without a cost ledger.
    cost_id = key or f"cost_llm_{secrets.token_hex(12)}"
    if not ledger.hold_cost(engagement_id, cost_id):
        return None
    result = call()
    if result.estimated_cost_cents <= 0:
        ledger.release_cost(cost_id)
        return result
    record_draft_cost(result, ledger=ledger, engagement_id=engagement_id, purpose=purpose,
                      job_id=job_id, cost_id=cost_id, step=step)
    return result


def record_draft_cost(result, *, ledger, engagement_id, purpose, job_id, cost_id, step=None):
    """Post usage after a single durable reservation, including an internal mailbox check."""
    ledger.debit(CostEntry(
        id=cost_id, engagement_id=engagement_id, job_id=job_id, category="llm",
        amount_cents=result.estimated_cost_cents,
        metadata={
            "purpose": purpose, "step": step, "cost_basis": result.cost_basis,
            "openinference_trace_id": getattr(result, "openinference_trace_id", None),
            "cost_micro_usd": result.cost_micro_usd,
            "prompt_tokens": result.prompt_tokens, "output_tokens": result.output_tokens,
        },
    ))
