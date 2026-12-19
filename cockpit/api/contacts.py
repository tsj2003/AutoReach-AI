"""
REST API: Contacts (Prospects)

GET    /api/contacts?campaign_id=&cursor=&limit=
POST   /api/contacts
POST   /api/contacts/upload
GET    /api/contacts/{id}
"""

from __future__ import annotations

import csv
import secrets
import sqlite3
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError

from engine.policies import get_plan_limits
from engine.storage.sqlite import ProspectLimitExceeded

from cockpit.api.deps import get_csv_ingest, get_current_user, get_store
from engine.auth import CurrentUser

router = APIRouter(prefix="/api/contacts", tags=["contacts"])


class ContactCreate(BaseModel):
    campaign_id: str
    email: str
    full_name: Optional[str] = None
    company: Optional[str] = None
    title: Optional[str] = None


@router.get("/summary")
def contacts_summary(
    campaign_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    eng = store.get_engagement(campaign_id, tenant_id=current_user.tenant_id)
    if not eng:
        raise HTTPException(404, "Campaign not found")
    total, with_email = store.prospect_counts(campaign_id)
    discovery = dict((getattr(eng, "metadata", {}) or {}).get("people_discovery") or {})
    return {
        "total": total,
        "with_email": with_email,
        "market_campaign": bool((eng.metadata or {}).get("market")),
        "without_email": total - with_email,
        "people_discovery": discovery,
    }


def _prospect_to_dict(p):
    from engine.signals.catalog import compute_gojiberry_scores

    research = p.research if isinstance(p.research, dict) else {}
    enrichment = research.get("enrichment") if isinstance(research.get("enrichment"), dict) else {}
    enr_fields = enrichment.get("fields") if isinstance(enrichment.get("fields"), dict) else {}
    # Older phone enrichments synthesized direct dials. Do not expose those legacy
    # numbers without source records or overwrite the raw import during a read.
    phone_enrichment = research.get("phone_enrichment") or {}
    phone_fields = (phone_enrichment.get("fields") or {}) if isinstance(phone_enrichment, dict) else {}
    if not phone_enrichment:
        phone_fields = research
    verified_address = (enr_fields.get("email") or "").strip().lower()
    email_status = "unknown"
    if verified_address and verified_address == (p.email or "").strip().lower():
        email_status = enrichment.get("verification_status") or "unknown"
    signals = list(research.get("signals") or [])
    stack = research.get("signal_stack") if isinstance(research.get("signal_stack"), dict) else None
    if not signals and stack and isinstance(stack.get("evidence"), list):
        signals = list(stack.get("evidence") or [])

    fit = research.get("fit") or ("bad_fit" if p.status == "disqualified" else "good_fit")
    scores = compute_gojiberry_scores(
        lead_score=research.get("lead_score"),
        fit_status=fit,
        title=p.title,
        company_name=p.company,
        signals=signals,
        intent_type=research.get("intent_type"),
    )
    return {
        "id": p.id, "engagement_id": p.engagement_id, "email": p.email,
        "email_2": research.get("email_2") or enr_fields.get("email_2"),
        "email_3": research.get("email_3") or enr_fields.get("email_3"),
        "phone": phone_fields.get("phone") or enr_fields.get("phone") or (p.raw or {}).get("phone"),
        "phone_2": phone_fields.get("phone_2") or enr_fields.get("phone_2"),
        "phone_3": phone_fields.get("phone_3") or enr_fields.get("phone_3"),
        "email_verification": email_status,
        "permission_source": research.get("permission_source") if research.get("market_key") else None,
        "market_segment": research.get("market_segment") if research.get("market_key") else None,
        "email_provider": enrichment.get("provider_used") if email_status != "unknown" else None,
        "full_name": p.full_name, "company": p.company, "title": p.title,
        "linkedin_url": research.get("linkedin_url") or (p.raw or {}).get("linkedin_url"),
        "location": research.get("location") or (p.raw or {}).get("location"),
        "status": p.status,
        "fit": fit,
        "reject_reason": research.get("reject_reason"),
        "reject_notes": research.get("reject_notes"),
        "bounced": bool(research.get("bounced", False)),
        "unsubscribed": p.status == "unsubscribed" or bool(research.get("unsubscribed", False)),
        "red_listed": bool(research.get("red_listed", False)),
        "blocked": bool(research.get("blocked", False)),
        "company_blocked": bool(research.get("company_blocked", False)),
        "enriching_email": bool(research.get("enriching_email", False)),
        "enriching_phone": bool(research.get("enriching_phone", False)),
        "scoring": research.get("scoring", scores["scoring"]),
        "intent_scoring": research.get("intent_scoring", scores["intent_scoring"]),
        "total_scoring": research.get("total_scoring", scores["total_scoring"]),
        "score_reasoning": research.get("score_reasoning", scores["score_reasoning"]),
        "intent": scores["intent"],
        "intent_type": scores["intent_type"],
        "intent_keyword": scores["intent_keyword"],
        "signals": signals,
        # US-003: expose the buying-signal stack (score + cited evidence) so the
        # UI can show WHY this prospect exists.
        "signal_stack": stack,
        "created_at": p.created_at.isoformat() if p.created_at else None,
    }


@router.get("")
def list_contacts(
    campaign_id: str,
    cursor: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    status: Optional[str] = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    if not store.get_engagement(campaign_id, tenant_id=current_user.tenant_id):
        raise HTTPException(404, "Campaign not found")

    items, next_cursor = store.list_prospects_cursor(
        campaign_id,
        cursor=cursor,
        limit=limit,
        status=status,
    )
    return {
        "data": [_prospect_to_dict(p) for p in items],
        "next_cursor": next_cursor,
        "has_more": next_cursor is not None,
    }


@router.post("", status_code=201)
def create_contact(
    body: ContactCreate,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    if not store.get_engagement(body.campaign_id, tenant_id=current_user.tenant_id):
        raise HTTPException(404, "Campaign not found")
    from engine.core.types import Account, Prospect
    from engine.services.accounts import account_id_for, normalize_company_domain
    from engine.services.csv_ingest import EMAIL_RE

    email = body.email.strip().lower()
    if not EMAIL_RE.fullmatch(email):
        raise HTTPException(422, "Enter a valid email address.")
    domain = normalize_company_domain(body.company) or normalize_company_domain(email.rpartition("@")[2])
    account = None
    research = {}
    if domain:
        identity = dict(tenant_id=current_user.tenant_id, engagement_id=body.campaign_id,
                        company_domain=domain)
        account = Account(id=account_id_for(**identity), company_name=body.company, **identity)
        research = {"account_id": account.id, "company_domain": account.company_domain}
    prospect = Prospect(
        id=f"p_{secrets.token_hex(12)}", engagement_id=body.campaign_id, email=email,
        full_name=body.full_name, company=body.company, title=body.title, research=research,
    )
    try:
        created = store.import_prospects(
            body.campaign_id, [prospect], account=account,
            max_total=get_plan_limits(current_user.plan).max_leads_total,
        )
    except ProspectLimitExceeded as exc:
        raise HTTPException(403, str(exc)) from exc
    if not created:
        raise HTTPException(409, "This email address is already in the campaign.")
    return _prospect_to_dict(store.get_prospect(prospect.id))


@router.post("/upload")
def upload_contacts(
    campaign_id: str,
    file: UploadFile = File(...),
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
    csv_ingest=Depends(get_csv_ingest),
):
    if not store.get_engagement(campaign_id, tenant_id=current_user.tenant_id):
        raise HTTPException(404, "Campaign not found")

    # Keep CSV parsing and synchronous SQL off the ASGI event loop.
    raw = file.file.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", errors="replace")

    try:
        result = csv_ingest.ingest_text(
            engagement_id=campaign_id, text=text,
            max_total=get_plan_limits(current_user.plan).max_leads_total,
        )
    except ProspectLimitExceeded as exc:
        raise HTTPException(403, str(exc)) from exc
    except csv.Error as exc:
        raise HTTPException(422, f"Cannot read this CSV: {exc}") from exc
    except OperationalError as exc:
        if getattr(exc.orig, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise HTTPException(503, "Import paused because the database is busy. Retry the file.",
                                headers={"Retry-After": "5"}) from exc
        raise
    if result.errors:
        raise HTTPException(422, " ".join(result.errors))
    return {
        "total_rows": result.total_rows,
        "loaded": result.loaded,
        "skipped_invalid_email": result.skipped_invalid_email,
        "skipped_duplicates": result.skipped_duplicates,
        "skipped_existing": result.skipped_existing,
        "errors": result.errors,
    }


@router.get("/{prospect_id}")
def get_contact(
    prospect_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    p = store.get_prospect(prospect_id)
    if not p:
        raise HTTPException(404, "Contact not found")
    eng = store.get_engagement(p.engagement_id, tenant_id=current_user.tenant_id)
    if not eng:
        raise HTTPException(403, "Access denied")
    return _prospect_to_dict(p)



class AttachContactSignalRequest(BaseModel):
    signal_type: str = "SEARCH_KEYWORD"
    title: Optional[str] = None
    description: Optional[str] = None
    intent: Optional[str] = None
    intent_keyword: Optional[str] = None
    source_url: Optional[str] = None
    confidence: Optional[float] = None
    lead_score: Optional[float] = None


class RejectContactRequest(BaseModel):
    reason: str
    fit: str = "bad_fit"
    notes: Optional[str] = None


@router.post("/{prospect_id}/signals")
def attach_contact_signal(
    prospect_id: str,
    body: AttachContactSignalRequest,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    """Attach a Gojiberry buying signal to a contact and recompute dual-axis scores."""
    from datetime import datetime, timezone
    from engine.core.types import Prospect
    from engine.signals.catalog import compute_gojiberry_scores, resolve_signal_type

    p = store.get_prospect(prospect_id)
    if not p:
        raise HTTPException(404, "Contact not found")
    eng = store.get_engagement(p.engagement_id, tenant_id=current_user.tenant_id)
    if not eng:
        raise HTTPException(403, "Access denied")

    resolved = resolve_signal_type(body.signal_type)
    canonical_code = resolved.code if resolved else body.signal_type.strip().upper()
    research = dict(p.research or {})
    signals = list(research.get("signals") or [])
    sig_entry = {
        "signal_type": canonical_code,
        "name": resolved.name if resolved else canonical_code,
        "intent_points": resolved.intent_points if resolved else 2,
        "title": body.title or body.intent or (resolved.name if resolved else canonical_code),
        "description": body.description or body.intent or "",
        "intent": body.intent or body.title or (resolved.name if resolved else canonical_code),
        "intent_keyword": body.intent_keyword,
        "confidence": body.confidence if body.confidence is not None else 0.88,
        "source_url": body.source_url,
        "detected_at": datetime.now(timezone.utc).isoformat(),
    }
    signals.append(sig_entry)
    research["signals"] = signals
    if body.lead_score is not None:
        research["lead_score"] = body.lead_score

    scores = compute_gojiberry_scores(
        lead_score=research.get("lead_score"),
        fit_status=research.get("fit"),
        title=p.title,
        company_name=p.company,
        signals=signals,
        intent_type=canonical_code,
    )
    research.update(scores)

    updated = Prospect(
        id=p.id,
        engagement_id=p.engagement_id,
        email=p.email,
        full_name=p.full_name,
        company=p.company,
        title=p.title,
        raw=dict(p.raw or {}),
        research=research,
        status=p.status,
        created_at=p.created_at,
    )
    store.save_prospect(updated, tenant_id=current_user.tenant_id)
    return _prospect_to_dict(updated)


@router.post("/{prospect_id}/reject")
def reject_contact(
    prospect_id: str,
    body: RejectContactRequest,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    """Reject or update fit status of a contact with Gojiberry's 10 ContactRejectReason codes."""
    from datetime import datetime, timezone
    from engine.core.types import Prospect
    from engine.signals.catalog import VALID_REJECT_REASON_CODES, compute_gojiberry_scores

    p = store.get_prospect(prospect_id)
    if not p:
        raise HTTPException(404, "Contact not found")
    eng = store.get_engagement(p.engagement_id, tenant_id=current_user.tenant_id)
    if not eng:
        raise HTTPException(403, "Access denied")

    reason_code = body.reason.strip().lower()
    if reason_code not in VALID_REJECT_REASON_CODES:
        raise HTTPException(
            400,
            f"Invalid reject reason '{body.reason}'. Allowed: {sorted(VALID_REJECT_REASON_CODES)}",
        )
    fit_state = body.fit.strip().lower()
    if fit_state not in ("good_fit", "bad_fit", "pending"):
        raise HTTPException(400, "fit must be one of: good_fit, bad_fit, pending")

    research = dict(p.research or {})
    research["fit"] = fit_state
    research["reject_reason"] = reason_code
    research["reject_notes"] = body.notes
    research["rejected_at"] = datetime.now(timezone.utc).isoformat()

    scores = compute_gojiberry_scores(
        lead_score=research.get("lead_score"),
        fit_status=fit_state,
        title=p.title,
        company_name=p.company,
        signals=research.get("signals") or [],
    )
    research.update(scores)

    new_status = "disqualified" if fit_state == "bad_fit" else p.status
    updated = Prospect(
        id=p.id,
        engagement_id=p.engagement_id,
        email=p.email,
        full_name=p.full_name,
        company=p.company,
        title=p.title,
        raw=dict(p.raw or {}),
        research=research,
        status=new_status,
        created_at=p.created_at,
    )
    store.save_prospect(updated, tenant_id=current_user.tenant_id)
    return _prospect_to_dict(updated)
