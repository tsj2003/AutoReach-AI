"""Source-backed research and an explicit, paused campaign handoff."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from sqlalchemy.exc import OperationalError

from cockpit.api.deps import get_current_user, get_store
from cockpit.services import hiring_watches
from cockpit.services.hiring import JOB_URL, TOPICS, HiringUnavailable, feed
from engine.auth import CurrentUser
from engine.policies.plan_limits import CampaignLimitExceeded, get_plan_limits
from engine.services.operations import OperationsService
from engine.storage.market import MarketMissing, market_write
from engine.storage.sqlite import ProspectLimitExceeded

router = APIRouter(prefix="/api/market", tags=["market"])
INDEX = Path(__file__).parents[1] / "static/dashboard/market/cordis.json"
TECH = INDEX.with_name("technology.json")
Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180,
                                       pattern=r"^[^\x00-\x1f\x7f{}<>]+$")]


@router.get("/hiring")
def hiring(response: Response, role: str = "All roles", page: int = Query(1, ge=1, le=3)):
    # The browser drops expired listings too, including in a tab left open.
    response.headers["Cache-Control"] = "no-store"
    if role not in TOPICS:
        raise HTTPException(422, "Choose one of the available roles.")
    try:
        return {**feed.page(role, page), "roles": TOPICS}
    except HiringUnavailable as exc:
        raise HTTPException(503, "Hiring data is unavailable. Try again later or search EU projects or your CSV.",
                            headers={"Retry-After": str(exc.retry_after)}) from None


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class WatchChange(Input):
    role: str = Field(min_length=1, max_length=40)
    action: Literal["start", "review", "stop"]
    generation: str | None = Field(default=None, min_length=32, max_length=32)
    revision: int | None = Field(default=None, ge=0, strict=True)


@router.get("/watches")
def list_watches(response: Response, user: CurrentUser = Depends(get_current_user), store=Depends(get_store)):
    response.headers["Cache-Control"] = "no-store"
    return {**hiring_watches.read(store, user.tenant_id), "can_manage": user.role in ("owner", "admin")}


@router.post("/watches")
def change_watch(body: WatchChange, response: Response, user: CurrentUser = Depends(get_current_user),
                 store=Depends(get_store)):
    if user.role not in ("owner", "admin"):
        raise HTTPException(403, "Ask a workspace owner or administrator to manage hiring watches.")
    if body.role not in TOPICS:
        raise HTTPException(422, "Choose one of the available roles.")
    if not hiring_watches.change(store, user.tenant_id, body.role, body.action, body.generation, body.revision):
        raise HTTPException(409, "This watch changed. Refresh to review the latest version.")
    return list_watches(response, user, store)


class Contact(Input):
    email: str = Field(min_length=5, max_length=254)
    name: Line | None = None
    title: Line | None = None

    @field_validator("email")
    @classmethod
    def address(cls, value):
        value = value.lower()
        if (".." in value or ".@" in value or not re.fullmatch(
                r"[a-z0-9_][a-z0-9_.+%'!-]{0,63}@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
                r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+", value)):
            raise ValueError("Check the contact email.")
        return value


class Account(Input):
    source: Literal["technology", "cordis", "hiring", "csv"]
    key: Line
    name: Line
    segment: Line
    opening: Line | None = None
    project: str | None = Field(default=None, pattern=r"^\d{9}$")
    listing: str | None = Field(default=None, max_length=550)
    contact: Contact | None = None


class Followup(Input):
    wait_days: int = Field(strict=True, ge=1, le=90)
    subject: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f<>]+$")
    message: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00<>]+$")


class Experiment(Input):
    request_id: UUID
    name: Line
    audience: Line
    offer: str = Field(min_length=1, max_length=750, pattern=r"^[^{}<>\x00]+$")
    subject: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f<>]+$")
    message: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00<>]+$")
    budget_cents: int = Field(strict=True, ge=1, le=1_000_000_000)
    accounts: list[Account] = Field(min_length=1, max_length=50)
    followups: list[Followup] = Field(default_factory=list, max_length=2)
    permission_source: Line | None = None

    @model_validator(mode="after")
    def review(self):
        for step in [self, *self.followups]:
            if "{offer}" in step.subject and ("\n" in self.offer or "\r" in self.offer):
                raise ValueError("Keep the offer to one line when using it in the subject.")
            for template in (step.subject, step.message):
                extra = re.sub(r"\{(first_name|company|offer|icp_fact)\}", "", template)
                if "{" in extra or "}" in extra:
                    raise ValueError("Use only the displayed message fields.")
        keys = {(a.source, a.key) for a in self.accounts}
        emails = [a.contact.email for a in self.accounts if a.contact]
        if len(keys) != len(self.accounts) or len(set(emails)) != len(emails):
            raise ValueError("Choose each company and address only once.")
        if emails and not self.permission_source:
            raise ValueError("Record how you have permission to contact the selected people.")
        return self


class AddContact(Input):
    key: str = Field(min_length=1, max_length=200)
    contact: Contact
    permission_source: Line


@lru_cache(maxsize=1)
def _index():
    data = json.loads(INDEX.read_text(encoding="utf-8"))
    return data, {(firm, project) for firm, project, *_ in data["links"]}


@lru_cache(maxsize=1)
def _technology():
    return json.loads(TECH.read_text(encoding="utf-8"))


def _account(item: Account) -> dict:
    data = dict(key=item.source + ":" + item.key, name=item.name, source=item.source,
                segment=item.segment, opening=item.opening)
    if item.source == "cordis":
        try:
            index, pairs = _index()
        except (OSError, ValueError, KeyError):
            raise HTTPException(503, "The EU project index is unavailable. Your selection is unchanged.") from None
        if (item.key, item.project) not in pairs or index["companies"][item.key][0] != item.name:
            raise HTTPException(409, "The project index changed. Check the company and project again.")
        acronym, signed, start, end, topics = index["projects"][item.project]
        if item.segment not in topics:
            raise HTTPException(422, "Select a topic listed on this project.")
        data.update(url="https://cordis.europa.eu/project/id/" + item.project,
                    evidence=f"{acronym} · EC signed {signed} · scheduled start {start}", snapshot=index["archiveDate"])
    elif item.source == "technology":
        try:
            index = _technology()
            company = index["companies"].get(item.key)
        except (OSError, ValueError, KeyError):
            raise HTTPException(503, "The company directory is unavailable. Retry later.") from None
        if not company or company[0] != item.name or item.segment not in company[3] + company[4]:
            raise HTTPException(409, "The directory changed. Recheck the company and topic.")
        data.update(url="https://www.wikidata.org/wiki/" + item.key,
                    evidence="Wikidata · directory entry " + index["archiveDate"], snapshot=index["archiveDate"])
    elif item.source == "hiring":
        match = JOB_URL.fullmatch(item.listing or "")
        if not match or match[1] != item.key:
            raise HTTPException(422, "Choose a valid Himalayas company source.")
        # A saved reference is not an assertion that a role is still open.
        data.update(url=item.listing, evidence="Himalayas reference · recheck availability")
    else:
        data.update(evidence="Operator CSV")
    return data


def _row(account, contact, permission_source):
    return dict(company=account["name"], email=contact.email, full_name=contact.name, title=contact.title,
                research={"market_key": account["key"], "market_segment": account["segment"],
                          "market_opening": account["opening"] or "",
                          "permission_source": permission_source})


@contextmanager
def _write(store, user, cid):
    try:
        with market_write(store, user.tenant_id, cid) as (tx, events):
            yield tx, OperationsService(store=tx, events=events)
    except MarketMissing:
        raise HTTPException(404, "Saved company not found.") from None
    except (CampaignLimitExceeded, ProspectLimitExceeded) as exc:
        raise HTTPException(403, str(exc)) from exc
    except OperationalError as exc:
        if getattr(exc.orig, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise HTTPException(503, "The database is busy. Retry with the same selection.",
                                headers={"Retry-After": "5"}) from exc
        raise


@router.post("/campaigns", status_code=201)
def save_experiment(body: Experiment, response: Response, user: CurrentUser = Depends(get_current_user),
                    store=Depends(get_store)):
    """No model, mailbox, scheduler, or activation call. Roll back the whole draft on any error."""
    cid = "eng_" + hashlib.sha256(f"{user.tenant_id}:{body.request_id}".encode()).hexdigest()[:32]
    # Preserve the pre-sequence request fingerprint for retries of older drafts.
    digest = hashlib.sha256(body.model_dump_json(exclude=None if body.followups else {"followups"}).encode()).hexdigest()
    accounts = [_account(a) for a in body.accounts]
    rows = [_row(a, i.contact, body.permission_source) for a, i in zip(accounts, body.accounts) if i.contact]
    with _write(store, user, cid) as (tx, ops):
        current = tx.get_engagement(cid, tenant_id=user.tenant_id)
        if current:
            if (current.metadata.get("market") or {}).get("request_digest") != digest:
                raise HTTPException(409, "This list has already been saved. Open Campaigns to review it.")
            response.status_code = 200
            return {"id": cid, "status": current.status, "replayed": True}
        copy = {"subject_template": body.subject, "body_template": body.message}
        sequence = [dict(step=1, channel="email", kind="EMAIL", wait_days=0, **copy)]
        for number, step in enumerate(body.followups, 2):
            sequence.append(dict(step=number, channel="email", kind="EMAIL", wait_days=step.wait_days,
                                 subject_template=step.subject, body_template=step.message))
        settings = {**copy, "message_mode": "template", "agent_type": "copilot", "reply_mode": "hitl",
                    "sequence": sequence}
        ops.create_engagement(
            id=cid, tenant_id=user.tenant_id, enforce_plan=True, status="paused",
            customer_name=body.name, offer=body.offer, icp_description=body.audience,
            monthly_budget_cents=body.budget_cents,
            metadata={**settings, "market": {"request_digest": digest, "accounts": accounts}},
        )
        ops.create_agent(engagement_id=cid, config={**settings, "personalize": False, "send_gap_seconds": 60})
        if rows:
            ops.import_prospects(cid, rows, max_total=get_plan_limits(user.plan).max_leads_total)
    return {"id": cid, "status": "paused", "replayed": False}


@router.post("/campaigns/{campaign_id}/contacts", status_code=201)
def link_contact(campaign_id: str, body: AddContact, user: CurrentUser = Depends(get_current_user),
                 store=Depends(get_store)):
    with _write(store, user, campaign_id) as (tx, ops):
        eng = tx.get_engagement(campaign_id, tenant_id=user.tenant_id)
        companies = (eng.metadata.get("market") or {}).get("accounts", []) if eng else []
        account = next((a for a in companies if a["key"] == body.key), None)
        if not account:
            raise HTTPException(404, "Saved company not found.")
        if eng.status != "paused":
            raise HTTPException(409, "Only a paused campaign can accept a shortlist contact.")
        added = ops.import_prospects(campaign_id, [_row(account, body.contact, body.permission_source)],
                                     max_total=get_plan_limits(user.plan).max_leads_total)
        if not added:
            raise HTTPException(409, "This email is already in the campaign. Review Contacts.")
        return {"added": added, "opted_out": tx.address_suppressed(campaign_id, body.contact.email)}
