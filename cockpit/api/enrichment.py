"""Enrichment API."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from cockpit.api.deps import get_current_user, get_ledger, get_store
from engine.auth import CurrentUser
from engine.enrichment.models import EnrichmentRequest
from engine.enrichment.waterfall import EnrichmentWaterfall
from engine.signals.feature_flags import is_enrichment_enabled

router = APIRouter(prefix="/api/enrichment", tags=["enrichment"])


class EnrichProspectRequest(BaseModel):
    required_fields: list[str] = []


def _require_enrichment() -> None:
    if not is_enrichment_enabled():
        raise HTTPException(
            503,
            "Enrichment is disabled (set AUTOREACH_ENRICHMENT_ENABLED=1 to enable)",
        )


@router.get("/providers")
def list_providers(current_user: CurrentUser = Depends(get_current_user)):
    _require_enrichment()
    wf = EnrichmentWaterfall()
    configured = sum(1 for p in wf.list_providers() if p.get("configured"))
    return {
        "providers": wf.list_providers(),
        "configured_count": configured,
        "total_registered": len(wf.list_providers()),
        "enabled": True,
    }


@router.post("/prospect/{prospect_id}")
def enrich_prospect(
    prospect_id: str,
    body: EnrichProspectRequest,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
    ledger=Depends(get_ledger),
):
    _require_enrichment()
    prospect = store.get_prospect(prospect_id)
    if not prospect:
        raise HTTPException(404, "Prospect not found")
    eng = store.get_engagement(prospect.engagement_id, tenant_id=current_user.tenant_id)
    if not eng:
        raise HTTPException(403, "Access denied")

    profile = {
        "email": prospect.email,
        "full_name": prospect.full_name,
        "company": prospect.company,
        "title": prospect.title,
        "company_domain": prospect.company,
    }
    req = EnrichmentRequest(
        tenant_id=current_user.tenant_id,
        prospect_id=prospect_id,
        email=prospect.email,
        company_domain=prospect.company,
        company_name=prospect.company,
        full_name=prospect.full_name,
        required_fields=body.required_fields,
    )
    result = EnrichmentWaterfall().enrich(
        req,
        profile=profile,
        ledger=ledger,
        engagement_id=prospect.engagement_id,
        min_confidence=0.5,
    )

    # Persist enrichment onto the prospect when new fields are found.
    written = False
    if result.fields and result.provider_used != "profile_data":
        from engine.core.types import Prospect

        research = dict(prospect.research or {})
        if result.fields.get("email_2"):
            research["email_2"] = result.fields["email_2"]
        if result.fields.get("email_3"):
            research["email_3"] = result.fields["email_3"]
        research["enriching_email"] = False
        research["enrichment"] = {
            "provider_used": result.provider_used,
            "providers_attempted": result.providers_attempted,
            "verification_status": result.verification_status.value,
            "confidence": result.confidence,
            "fields": result.fields,
            "email_2": result.fields.get("email_2"),
            "email_3": result.fields.get("email_3"),
            "cost_micro_usd": result.total_cost_micro_usd,
            "trace_id": result.trace_id,
            "enriched_at": datetime.now(timezone.utc).isoformat(),
        }
        # Preserve the address chosen by the operator. A provider may return a different person.
        email = prospect.email or result.fields.get("email")
        store.save_prospect(
            Prospect(
                id=prospect.id,
                engagement_id=prospect.engagement_id,
                email=email,
                full_name=result.fields.get("full_name") or prospect.full_name,
                company=result.fields.get("company") or prospect.company,
                title=result.fields.get("title") or prospect.title,
                raw=dict(prospect.raw or {}),
                research=research,
                status=prospect.status,
                created_at=prospect.created_at,
            ),
            tenant_id=current_user.tenant_id,
        )
        written = True

    return {
        "ok": True,
        "job_id": result.job_id,
        "providers_attempted": result.providers_attempted,
        "provider_used": result.provider_used,
        "fields": result.fields,
        "verification_status": result.verification_status.value,
        "confidence": result.confidence,
        "cost_micro_usd": result.total_cost_micro_usd,
        "trace_id": result.trace_id,
        "persisted": written,
        "configuration_required": not result.fields.get("email") and not any(
            provider not in {"profile_data", "dns_mx", "inhouse_permutation_smtp"}
            for provider in result.providers_attempted
        ),
    }



class EnrichPhoneRequest(BaseModel):
    country_code: str = "+1"


class BatchEnrichRequest(BaseModel):
    campaign_id: str | None = None
    prospect_ids: list[str] = []
    enrich_phone: bool = False


@router.post("/prospect/{prospect_id}/phone")
def enrich_prospect_phone(
    prospect_id: str,
    body: EnrichPhoneRequest | None = None,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
):
    """Report only sourced company numbers. Empty results never overwrite contacts."""
    _require_enrichment()

    prospect = store.get_prospect(prospect_id)
    if not prospect:
        raise HTTPException(404, "Prospect not found")
    eng = store.get_engagement(prospect.engagement_id, tenant_id=current_user.tenant_id)
    if not eng:
        raise HTTPException(403, "Access denied")

    from engine.enrichment.providers import InHousePhoneOsintProvider

    osint_provider = InHousePhoneOsintProvider(crawl_web=False, check_rdap=False, check_sec_edgar=False)
    osint_res = osint_provider.enrich(
        EnrichmentRequest(
            prospect_id=prospect.id,
            tenant_id=current_user.tenant_id,
            full_name=prospect.full_name,
            email=prospect.email,
            company_name=prospect.company,
            company_domain=(prospect.research or {}).get("company_domain") or prospect.company,
            required_fields=["phone"],
        )
    )

    fields = osint_res.fields if osint_res.success else {}
    if fields.get("phone"):
        research = dict(prospect.research or {})
        research.update({k: v for k, v in fields.items() if k != "phone_osint"})
        research["phone_enrichment"] = {
            "provider_used": osint_res.provider_id,
            "fields": fields,
            "confidence": osint_res.confidence,
            "enriched_at": datetime.now(timezone.utc).isoformat(),
        }
        store.save_prospect(replace(prospect, research=research), tenant_id=current_user.tenant_id)
    return {
        "ok": True,
        "prospect_id": prospect.id,
        "providers_attempted": [osint_res.provider_id],
        "provider_used": osint_res.provider_id if fields else None,
        "verification_status": osint_res.verification_status.value,
        "confidence": osint_res.confidence if fields else None,
        "fields": fields,
        "phone": fields.get("phone"),
        "phone_e164": fields.get("phone_e164"),
        "phone_2": fields.get("phone_2"),
        "phone_3": fields.get("phone_3"),
        "phone_osint": fields.get("phone_osint", {}),
        "message": osint_res.error,
        "enriching_phone": False,
        "persisted": bool(fields.get("phone")),
    }


@router.post("/batch")
def enrich_batch(
    body: BatchEnrichRequest,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
    ledger=Depends(get_ledger),
):
    """Run waterfall email (and optional phone) enrichment across a batch of prospects."""
    _require_enrichment()
    prospect_ids = list(dict.fromkeys(body.prospect_ids or []))
    if len(prospect_ids) > 50:
        raise HTTPException(422, "Choose at most 50 contacts per request.")
    if not prospect_ids and body.campaign_id:
        eng = store.get_engagement(body.campaign_id, tenant_id=current_user.tenant_id)
        if not eng:
            raise HTTPException(404, "Campaign not found")
        prospect_ids = [p.id for p in store.list_prospects(body.campaign_id, limit=51)]
        if len(prospect_ids) > 50:
            raise HTTPException(422, "Choose up to 50 contacts to enrich at a time.")

    results: list[dict] = []
    for pid in prospect_ids:
        p = store.get_prospect(pid)
        if not p or (body.campaign_id and p.engagement_id != body.campaign_id):
            continue
        eng = store.get_engagement(p.engagement_id, tenant_id=current_user.tenant_id)
        if not eng:
            continue
        res = enrich_prospect(
            prospect_id=pid,
            body=EnrichProspectRequest(required_fields=["email"]),
            current_user=current_user,
            store=store,
            ledger=ledger,
        )
        if body.enrich_phone:
            phone_res = enrich_prospect_phone(
                prospect_id=pid,
                body=EnrichPhoneRequest(),
                current_user=current_user,
                store=store,
            )
            res["phone"] = phone_res.get("phone")
            res["phone_2"] = phone_res.get("phone_2")
            res["phone_3"] = phone_res.get("phone_3")
        results.append({"prospect_id": pid, **res})

    return {
        "ok": True,
        "requested_count": len(prospect_ids),
        "processed_count": len(results),
        "enriched_count": sum(bool(r["persisted"]) for r in results),
        "verified_count": sum(r["verification_status"] == "verified" for r in results),
        "results": results,
    }
