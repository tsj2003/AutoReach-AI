"""
REST API: Inbox (Replies)

GET  /api/inbox?campaign_id=&status=
POST /api/inbox/{reply_id}/approve
POST /api/inbox/{reply_id}/discard
POST /api/inbox/{reply_id}/regenerate-draft
POST /api/inbox/{reply_id}/book-meeting
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from cockpit.api.deps import get_current_user, get_events, get_ledger, get_ops, get_store
from engine.auth import CurrentUser

router = APIRouter(prefix="/api/inbox", tags=["inbox"])


class SendReplyRequest(BaseModel):
    body_text: Optional[str] = None
    channel: Optional[str] = None
    split_into_parts: bool = False


def _split_into_bubbles(text: str) -> list[str]:
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    paragraphs = [p.strip() for p in cleaned.split("\n\n") if p.strip()]
    if len(paragraphs) > 1:
        return paragraphs[:4]
    sentences = [s.strip() for s in cleaned.replace("? ", "?\n").replace(". ", ".\n").splitlines() if s.strip()]
    return sentences[:4] if sentences else [cleaned]


def _reply_to_dict(r, prospect=None):
    cls_lower = (r.classification or "").lower()
    if cls_lower in ("interested", "positive", "meeting_request", "hot"):
        interested = True
    elif cls_lower in ("not_interested", "unsubscribe", "negative", "out_of_office"):
        interested = False
    else:
        interested = None

    # Phase one is email. Do not invent a channel, a classifier sentence, or a
    # meeting time when the stored reply has none.
    channel = "email"
    ai_draft = (r.suggested_reply or "").strip()
    parts = _split_into_bubbles(ai_draft)

    raw = dict(getattr(prospect, "raw", None) or {}) if prospect else {}
    return {
        "id": r.id,
        "engagement_id": r.engagement_id,
        "prospect_id": r.prospect_id,
        "prospect_name": prospect.full_name if prospect else None,
        "prospect_email": prospect.email if prospect else None,
        "prospect_company": prospect.company if prospect else None,
        "prospect_title": prospect.title if prospect else None,
        "channel": channel,
        "snippet": r.snippet,
        "classification": r.classification,
        "interested": interested,
        "interested_reasoning": None,
        "suggested_reply": r.suggested_reply or "",
        "ai_generated_reply": ai_draft,
        "parts": parts,
        "status": r.status,
        "received_at": r.received_at.isoformat() if r.received_at else None,
        "meeting_booked_at": raw.get("meeting_booked_at"),
        "gcal_event_id": raw.get("gcal_event_id"),
        "meet_link": raw.get("meet_link"),
        "gcal_html_link": raw.get("gcal_html_link"),
    }


@router.get("")
def list_inbox(
    campaign_id: str,
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=100, le=500),
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
    ops=Depends(get_ops),
):
    if not store.get_engagement(campaign_id, tenant_id=current_user.tenant_id):
        raise HTTPException(404, "Campaign not found")
    replies = list(ops.list_replies(campaign_id, status=status, limit=limit))
    return [_reply_to_dict(r, store.get_prospect(r.prospect_id)) for r in replies]


def _send_pending(reply_id, body_text, current_user, store, ops, events, ledger):
    from engine.services.reply_sender import ReplySender, reply_send_job_id

    reply = store.get_reply(reply_id)
    if not reply or not store.get_engagement(reply.engagement_id, tenant_id=current_user.tenant_id):
        raise HTTPException(404, "Reply not found")
    if reply.status == "sent":
        return {"ok": True, "sent": True, "already_sent": True}

    if reply.status not in {"pending", "approved"}:
        raise HTTPException(409, "This reply is no longer pending.")
    body = (reply.suggested_reply if body_text is None else body_text).strip()
    if not body:
        raise HTTPException(400, "Write a reply before sending.")
    sent = ReplySender(store=store, events=events, ledger=ledger).send(
        reply, body, tenant_id=current_user.tenant_id,
    )
    job = store.get_job(reply_send_job_id(reply_id))
    if not sent:
        latest = store.get_reply(reply_id)
        if not latest or latest.status not in {"pending", "approved"}:
            raise HTTPException(409, "This reply was already handled. Refresh to see the outcome.")
        if not job:
            raise HTTPException(409, "Reply unavailable. Check the recipient, original thread and sending mailbox.")
        if job.state == "running":
            raise HTTPException(409, "This reply is already being sent. Refresh to see the outcome.")
        if job.result.get("delivery_unknown"):
            raise HTTPException(409, "Delivery outcome unknown. Check Sent before taking any further action.")
        if job.result.get("policy_blocked"):
            raise HTTPException(409, job.last_error or "Sending is paused.")
        if job.result.get("dry_run"):
            raise HTTPException(409, "Preview mode. No email was sent.")
        raise HTTPException(502, "Mailbox did not confirm acceptance. Check the connection and try again.")

    # A concurrent request may have won with different text. Record only the
    # accepted body, never a losing request's edits.
    if (not job or job.state != "succeeded" or job.result.get("sent") is not True
            or job.result.get("dry_run") or not job.payload.get("body_text")):
        raise HTTPException(409, "Could not confirm the accepted reply. Check the sending mailbox.")
    accepted = job.payload["body_text"]
    if not ops.mark_reply_sent(reply_id, body=accepted):
        latest = store.get_reply(reply_id)
        if latest and latest.status == "sent":
            return {"ok": True, "sent": True, "already_sent": True}
        raise HTTPException(409, "Provider accepted this reply. Check Sent before taking any further action.")
    return {"ok": True, "sent": True, "via_mailbox": True, "parts": _split_into_bubbles(accepted)}


@router.post("/{reply_id}/approve")
def approve_reply(
    reply_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
    ops=Depends(get_ops),
    events=Depends(get_events),
    ledger=Depends(get_ledger),
):
    return _send_pending(reply_id, None, current_user, store, ops, events, ledger)


@router.post("/{reply_id}/send")
def send_custom_reply(
    reply_id: str,
    payload: Optional[SendReplyRequest] = None,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
    ops=Depends(get_ops),
    events=Depends(get_events),
    ledger=Depends(get_ledger),
):
    return _send_pending(reply_id, payload.body_text if payload else None, current_user,
                         store, ops, events, ledger)


@router.post("/{reply_id}/discard")
def discard_reply(
    reply_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
    ops=Depends(get_ops),
):
    reply = store.get_reply(reply_id)
    if not reply:
        raise HTTPException(404, "Reply not found")
    if not store.get_engagement(reply.engagement_id, tenant_id=current_user.tenant_id):
        raise HTTPException(403, "Access denied")
    if not ops.discard_reply(reply_id):
        raise HTTPException(409, "Reply is no longer pending.")
    return {"ok": True}




class BookMeetingRequest(BaseModel):
    start_iso: Optional[str] = None
    end_iso: Optional[str] = None
    timezone: Optional[str] = "America/New_York"
    title: Optional[str] = None
    description: Optional[str] = None
    create_meet: bool = True
    mailbox_id: Optional[str] = None


@router.post("/{reply_id}/book-meeting")
def book_meeting_from_reply(
    reply_id: str,
    body: Optional[BookMeetingRequest] = None,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
    ops=Depends(get_ops),
):
    """Book a Google Calendar event for an interested / meeting-intent reply.

    If start_iso is omitted, picks the next free 30-minute slot from freebusy.
    Persists meeting_booked_at / gcal_event_id / meet_link on prospect.raw and
    creates an engine Meeting row.
    """
    from cockpit.api.calendar import BookRequest, submit_booking

    body = body or BookMeetingRequest()
    reply = store.get_reply(reply_id)
    if not reply:
        raise HTTPException(404, "Reply not found")
    if not store.get_engagement(reply.engagement_id, tenant_id=current_user.tenant_id):
        raise HTTPException(403, "Access denied")
    prospect = store.get_prospect(reply.prospect_id)
    if not prospect or not prospect.email:
        raise HTTPException(400, "Prospect email required to send Calendar invite")

    result = submit_booking(
        BookRequest(
            **body.model_dump(),
            prospect_email=prospect.email,
            prospect_name=prospect.full_name,
            campaign_id=reply.engagement_id,
            prospect_id=reply.prospect_id,
            reply_id=reply.id,
        ),
        tenant_id=current_user.tenant_id,
        store=store,
        ops=ops,
    )
    if not result.get("already_booked") and reply.status in {"pending", "approved"}:
        confirmation = f"I scheduled our intro for {result['start_iso']}."
        if result.get("meet_link"):
            confirmation += f" Here is the meeting link: {result['meet_link']}"
        if ops.update_reply_draft(reply_id, suggested_reply=confirmation):
            result["suggested_reply"] = confirmation
    return result


@router.post("/{reply_id}/regenerate-draft")
def regenerate_draft(
    reply_id: str,
    current_user: CurrentUser = Depends(get_current_user),
    store=Depends(get_store),
    ledger=Depends(get_ledger),
    ops=Depends(get_ops),
):
    """Re-run Gemini classification + draft on an existing reply."""
    reply = store.get_reply(reply_id)
    if not reply:
        raise HTTPException(404, "Reply not found")
    eng = store.get_engagement(reply.engagement_id, tenant_id=current_user.tenant_id)
    if not eng:
        raise HTTPException(403, "Access denied")

    from engine.llm import build_llm_client, classify_and_draft
    from engine.llm.metering import metered_draft
    from engine.services.reply_detector import _proposed_calendar_slots
    from engine.signals.feature_flags import is_reply_ai_enabled

    if reply.status not in {"pending", "approved"} or reply.classification in {
        "unsubscribe", "do_not_contact", "auto", "out_of_office", "not_interested",
    }:
        raise HTTPException(409, "This reply is not eligible for a draft.")
    client = build_llm_client()
    if not is_reply_ai_enabled() or not client.has_api_key:
        raise HTTPException(409, "AI drafting is unavailable. Write a reply manually.")
    result = metered_draft(
        lambda: classify_and_draft(
            snippet=reply.snippet, booking_url=eng.booking_url or "",
            proposed_slots=_proposed_calendar_slots(store, eng.id), client=client,
        ),
        ledger=ledger, engagement_id=eng.id, purpose="reply_regenerate",
    )
    if result is None:
        raise HTTPException(409, "No campaign drafting budget remains.")
    if result.fallback_used or not result.suggested_reply:
        raise HTTPException(502, "AI did not produce a new draft. Your draft is unchanged.")
    if not ops.update_reply_draft(reply_id, suggested_reply=result.suggested_reply):
        raise HTTPException(409, "This reply has already been handled.")
    return {"ok": True, "classification": result.classification,
            "suggested_reply": result.suggested_reply, "fallback_used": False}
