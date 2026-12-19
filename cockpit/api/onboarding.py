"""Fast onboarding — the '3-minute setup'.

POST /api/onboarding/analyze-website  → read the user's site, draft a campaign
scaffold (offer, ICP, client cure, signal matrix, first email) for review.

JWT-scoped and rate-limited (it fetches an external URL, so it's both auth-gated
and throttled against abuse).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from cockpit.api.deps import get_current_user
from cockpit.api.ratelimit import rate_limit
from engine.auth import CurrentUser
from engine.llm.website_intake import analyze_website
from engine.services.people_discovery import discover_people_for_icp

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])


class AnalyzeWebsiteRequest(BaseModel):
    url: str = ""
    crawl_live: bool = False
    evidence_only: bool = False
    product_blurb: str = ""
    sells: str = ""
    buyers: str = ""
    market: str = ""


def _business_blurb(body: AnalyzeWebsiteRequest) -> str:
    parts: list[str] = []
    if body.sells.strip():
        parts.append(f"What we sell: {body.sells.strip()}")
    if body.buyers.strip():
        parts.append(f"Who buys it: {body.buyers.strip()}")
    if body.market.strip():
        parts.append(f"Market: {body.market.strip()}")
    if body.product_blurb.strip():
        parts.append(body.product_blurb.strip())
    return "\n".join(parts)


@router.post(
    "/analyze-website",
    dependencies=[Depends(rate_limit("onboarding-website", limit=20, window_seconds=3600))],
)
def analyze_website_endpoint(
    body: AnalyzeWebsiteRequest,
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    """Draft a campaign scaffold from a website or a short business description."""
    blurb = _business_blurb(body)
    url = (body.url or "").strip()
    if not url and not blurb:
        raise HTTPException(status_code=400, detail="Paste a website or describe what you sell.")
    if body.evidence_only:
        if len(url) > 1024 or len(blurb) > 1600:
            raise HTTPException(status_code=400, detail="Shorten the website or business description.")
        return analyze_website(url, page_html=None if url else "", product_blurb=blurb,
                               evidence_only=True).as_dict()
    if not url:
        return analyze_website("", page_html="", product_blurb=blurb).as_dict()
    if body.crawl_live:
        return analyze_website(url, crawl_company=True, product_blurb=blurb).as_dict()
    return analyze_website(url, product_blurb=blurb).as_dict()


class PreviewBuyersRequest(BaseModel):
    job_titles: list[str] = []
    industries: list[str] = []
    locations: list[str] = []
    search_keywords: list[str] = []
    cap: int = 20


@router.post(
    "/preview-buyers",
    dependencies=[Depends(rate_limit("onboarding-preview-buyers", limit=30, window_seconds=3600))],
)
def preview_buyers(
    body: PreviewBuyersRequest,
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    """Search the licensed people API for this ICP. Nothing is saved and nothing is invented."""
    result = discover_people_for_icp(
        job_titles=body.job_titles,
        search_keywords=body.search_keywords,
        industries=body.industries,
        locations=body.locations,
        max_results=body.cap,
        resolve_emails=False,
        crawl_team_pages=False,
    )
    if not user.tenant_id:
        raise HTTPException(status_code=401, detail="Tenant required")
    return result.to_dict()
