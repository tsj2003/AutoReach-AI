"""Measurement surfaces for the agency pilot. No mailbox or payment operations."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from cockpit.api.deps import get_current_user, get_store
from cockpit.api.ratelimit import rate_limit
from engine.auth import CurrentUser
from engine.storage import evidence
from engine.storage.market import workspace_results


def private(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/evidence", tags=["evidence"], dependencies=[Depends(private)])


def manager(user: CurrentUser = Depends(get_current_user), store=Depends(get_store)):
    account = store.get_user(user.user_id)
    if (not account or not account.is_active or account.tenant_id != user.tenant_id or account.role != "owner"
            or not user.is_owner()):
        raise HTTPException(403, "Only the workspace owner can manage this pilot.")
    return user


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Count = Annotated[int, Field(strict=True, ge=0, le=50)]


class Panel(Input):
    label: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{2,29}$")
    counts: dict[str, Count] = Field(min_length=1, max_length=len(evidence.PROVIDERS))
    consent: StrictBool


class Observation(Input):
    code: str = Field(pattern=r"^[a-f0-9]{32}$")
    provider: str = Field(min_length=1, max_length=20)
    folder: Literal["inbox", "secondary", "spam", "elsewhere", "missing"]
    observed: StrictBool


class RequestPilot(Input):
    interested: StrictBool
    offer: str = Field(min_length=1, max_length=50)


@router.get("/results")
def results(user=Depends(get_current_user), store=Depends(get_store)):
    return {"segments": workspace_results(store, user.tenant_id)}


@router.get("/panels")
def list_panels(user=Depends(manager), store=Depends(get_store)):
    return {"panels": evidence.panel_history(store, user.tenant_id)}


@router.post("/panels")
def open_panel(body: Panel, user=Depends(manager), store=Depends(get_store)):
    if not body.consent:
        raise HTTPException(400, "Confirm the panel members agreed to this test first.")
    try:
        panel_id = evidence.open_panel(store, user.tenant_id, body.label, body.counts)
    except evidence.CannotRecord as exc:
        raise HTTPException(409, str(exc)) from None
    return {"id": panel_id}


@router.post("/panels/{panel_id}/close")
def close_panel(panel_id: str, user=Depends(manager), store=Depends(get_store)):
    if not evidence.close_panel(store, user.tenant_id, panel_id):
        raise HTTPException(404, "Panel unavailable.")
    return {"closed": True}


@router.post("/observe", dependencies=[Depends(rate_limit("placement-observation", limit=50, window_seconds=300))])
def submit_observation(body: Observation, store=Depends(get_store)):
    if not body.observed or not evidence.observe(store, body.code, body.provider, body.folder):
        raise HTTPException(409, "Check the provider and link. A report can only be submitted once for an open panel.")
    return {"recorded": True}


@router.get("/pilot")
def pilot(user=Depends(manager), store=Depends(get_store)):
    return evidence.pilot_status(store, user)


@router.post("/pilot")
def indicate_interest(body: RequestPilot, user=Depends(manager), store=Depends(get_store)):
    if body.offer != evidence.OFFER:
        raise HTTPException(409, "This offer has changed. Reload and review the terms.")
    return evidence.pilot_interest(store, user, body.interested)


class RemovalRequest(Input):
    confirmed: StrictBool


def active_user(user=Depends(get_current_user), store=Depends(get_store)):
    account = store.get_user(user.user_id)
    if not account or not account.is_active or account.tenant_id != user.tenant_id:
        raise HTTPException(403, "Sign in with your current workspace account.")
    return user


@router.get("/removal")
def removal_status(user=Depends(active_user), store=Depends(get_store)):
    return evidence.request_removal(store, user)


@router.post("/removal")
def removal_request(body: RemovalRequest, user=Depends(active_user), store=Depends(get_store)):
    if not body.confirmed:
        raise HTTPException(400, "Confirm the request first.")
    return evidence.request_removal(store, user, create=True)
