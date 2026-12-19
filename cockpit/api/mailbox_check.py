"""Manual, owner-only checks. Neither the address nor the message is client-editable."""
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from cockpit.api.deps import get_current_user, get_events, get_ledger, get_store
from cockpit.api.ratelimit import rate_limit
from engine.auth import CurrentUser
from engine.services import check_calendar
from engine.services.google_calendar import (
    CalendarApiDisabled, CalendarApiError, CalendarInputError, CalendarNotConnected, CalendarSlotUnavailable,
)
from engine.services.mailbox_check import CheckError, MailboxCheck

router = APIRouter(prefix="/api/mailbox-check", tags=["mailboxes"])


def service(response: Response, current_user: CurrentUser = Depends(get_current_user),
            store=Depends(get_store), events=Depends(get_events), ledger=Depends(get_ledger)):
    response.headers["Cache-Control"] = "no-store"
    user = store.get_user(current_user.user_id)
    if (not current_user.is_owner() or not user or not user.is_active
            or user.role != "owner" or current_user.tenant_id != user.tenant_id):
        raise HTTPException(403, "Only the workspace owner can check linked mailboxes.")
    return MailboxCheck(store, events, ledger, current_user)


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Confirmed(Action):
    confirmed: StrictBool


class Access(Action):
    sender_id: str = Field(min_length=1, max_length=128)


class Send(Confirmed):
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    sender_id: str = Field(min_length=1, max_length=128)
    recipient_id: str = Field(min_length=1, max_length=128)


class Times(Action):
    timezone: str = Field(min_length=1, max_length=80)


class Invite(Times, Confirmed):
    start_iso: str = Field(min_length=1, max_length=48)


@contextmanager
def boundary():
    try:
        yield
    except CheckError as exc:
        raise HTTPException(409, str(exc)) from exc
    except CalendarNotConnected as exc:
        raise HTTPException(409, "Reconnect the sending Gmail account with Google Calendar access.") from exc
    except (CalendarInputError, CalendarSlotUnavailable, CalendarApiDisabled) as exc:
        raise HTTPException(409, str(exc)) from exc
    except CalendarApiError as exc:
        raise HTTPException(503, str(exc)) from exc


def require_confirmed(body):
    if not body.confirmed:
        raise HTTPException(422, "Confirm this action first.")


@router.get("")
def status(check=Depends(service)):
    return check.summary()


@router.post("/access", dependencies=[Depends(rate_limit("mailbox-access", limit=30, window_seconds=300))])
def access(body: Access, check=Depends(service)):
    with boundary():
        return check.access(body.sender_id)


@router.post("/send")
def send(body: Send, check=Depends(service)):
    require_confirmed(body)
    with boundary():
        check.send(body.sender_id, body.recipient_id, body.day)
    return check.summary()


@router.post("/{check_id}/reply")
def reply(check_id: str, body: Action, check=Depends(service)):
    with boundary():
        notice = check.read_reply(check_id)
    return {**check.summary(), "notice": notice}


@router.post("/{check_id}/times")
def times(check_id: str, body: Times, check=Depends(service)):
    with boundary():
        return {"slots": check_calendar.slots(check, check_id, body.timezone)}


@router.post("/{check_id}/invite")
def invite(check_id: str, body: Invite, check=Depends(service)):
    require_confirmed(body)
    with boundary():
        check_calendar.book(check, check_id, body.start_iso, body.timezone)
    return check.summary()


@router.post("/{check_id}/verify")
def verify(check_id: str, body: Action, check=Depends(service)):
    with boundary():
        check_calendar.verify(check, check_id)
    return check.summary()


@router.post("/{check_id}/cancel")
def cancel(check_id: str, body: Confirmed, check=Depends(service)):
    require_confirmed(body)
    with boundary():
        check_calendar.cancel(check, check_id)
    return check.summary()
