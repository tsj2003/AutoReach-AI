"""Create, verify and remove only the temporary event belonging to one mailbox check."""
from datetime import timedelta

from engine.services.google_calendar import (
    CalendarApiError, CalendarInputError, CalendarNotConnected, CalendarOutcomeUnknown,
    CalendarSlotUnavailable, GoogleCalendarService, mailbox_check_event_id, parse_calendar_time,
)
from engine.services.inbound import visible_reply
from engine.services.mailbox_check import CheckError, example_only, _find_reply, _live, _utc


class _VerifiedCalendar(GoogleCalendarService):
    """Share the identity verified for the sender. Never switch to a fallback calendar."""
    def __init__(self, check, sender):
        super().__init__(store=check.store, tenant_id=check.user.tenant_id, mailbox_id=sender.id)
        self.mailbox = self.resolve_mailbox()
        _, self.creds = check.gmail(sender)

    def _credentials(self, mailbox):
        if mailbox.id != self.mailbox.id or mailbox.email_address != self.mailbox.email_address:
            raise CalendarNotConnected("The connected mailbox changed.")
        return self.creds

    def events(self):
        return self._service(self.resolve_mailbox()).events()


def _title(check_id):
    return "Attainly test meeting " + check_id[-12:]


def _get_event(events, row, pair):
    """Re-read the server-derived event. Refuse edits, extra guests or changed organizer."""
    event_id = mailbox_check_event_id(row["id"])
    try:
        event = events.get(calendarId="primary", eventId=event_id).execute()
    except Exception as exc:
        status = getattr(getattr(exc, "resp", None), "status", None)
        if status in (404, 410) and row["state"] == "cancelling":
            return None
        raise CheckError("Google could not verify this test event. Check Calendar before continuing.") from exc
    if event.get("id") != event_id:
        raise CheckError("Google returned an unexpected event. Check Calendar.")
    if event.get("status") == "cancelled":
        return None
    sender, recipient = pair
    guests = [a.get("email", "").lower() for a in event.get("attendees", [])]
    marker = event.get("extendedProperties", {}).get("private", {}).get("attainlyMailboxCheck")
    start = _utc(row["calendar_start"])
    if (marker != row["id"] or event.get("summary") != _title(row["id"])
            or event.get("status") != "confirmed" or not event.get("etag") or event.get("recurrence")
            or event.get("organizer", {}).get("email", "").lower() != sender.email_address.lower()
            or guests != [recipient.email_address.lower()]
            or event.get("attendeesOmitted")
            or parse_calendar_time(event.get("start", {}).get("dateTime")) != start
            or parse_calendar_time(event.get("end", {}).get("dateTime")) != start + timedelta(minutes=30)):
        raise CheckError("The event or its guests changed. Review it in Google Calendar. No cancellation was sent.")
    return event


def _slots(service, timezone_name):
    return service.list_free_slots(days=7, max_slots=5, slot_minutes=30, timezone_name=timezone_name)


def slots(check, check_id, timezone_name):
    _, pair = check.current(check_id, "replied")
    return [slot.to_dict() for slot in _slots(_VerifiedCalendar(check, pair[0]), timezone_name)]


def book(check, check_id, start_iso, timezone_name):
    if not _live():
        raise CheckError("Live sending is disabled. No invitation was sent.")
    row, pair = check.current(check_id, "replied")
    sender, recipient = pair
    calendar = _VerifiedCalendar(check, sender)
    start = parse_calendar_time(start_iso)
    if not any(s.start == start for s in _slots(calendar, timezone_name)):
        raise CheckError("This slot is no longer offered. Refresh the available times.")
    # Re-read just this reply before inviting. A newer response stops the check.
    gmail, _ = check.gmail(sender)
    try:
        reply = _find_reply(gmail, row, sender.email_address.lower(), recipient.email_address.lower())
    except Exception as exc:
        raise CheckError("Could not confirm the test reply. No invitation was sent.") from exc
    if not reply or reply["id"] != row["reply_id"] or not example_only(visible_reply(reply)) or not _live():
        raise CheckError("The reply or sending status changed. No invitation was sent.")
    check.transition(check_id, "replied", "booking", pair=pair, calendar_start=start)
    try:
        created = calendar.book_event(
            prospect_email=recipient.email_address, prospect_name="Mailbox check",
            start_iso=start, end_iso=start + timedelta(minutes=30), timezone_name=timezone_name,
            title=_title(check_id), description="Temporary test between your own accounts. No attendance required.",
            create_meet=False, mailbox_check_id=check_id,
        )
        if created.event_id != mailbox_check_event_id(check_id):
            raise CalendarOutcomeUnknown("Unexpected event.")
    except CalendarOutcomeUnknown:
        check.transition(check_id, "booking", "calendar_unknown")
        raise CheckError("The invitation is unconfirmed. Check this event before taking further action.")
    except (CalendarApiError, CalendarInputError, CalendarNotConnected, CalendarSlotUnavailable):
        check.transition(check_id, "booking", "replied", calendar_start=None)
        raise
    except Exception as exc:
        check.transition(check_id, "booking", "calendar_unknown")
        raise CheckError("The invitation is unconfirmed. Check the event in Calendar.") from exc
    # A successful insert alone is not proof that Calendar still has this event.
    current = check.db.latest()
    if not _get_event(calendar.events(), current, pair):
        check.transition(check_id, "booking", "cancelled")
        return
    check.transition(check_id, "booking", "invited")


def verify(check, check_id):
    row, pair = check.current(check_id, "booking", "invited", "calendar_unknown", "cancelling")
    event = _get_event(_VerifiedCalendar(check, pair[0]).events(), row, pair)
    check.transition(check_id, row["state"], "invited" if event else "cancelled")


def cancel(check, check_id):
    row, pair = check.current(check_id, "invited")
    calendar = _VerifiedCalendar(check, pair[0])
    events = calendar.events()
    current = _get_event(events, row, pair)
    if not current:
        check.transition(check_id, "invited", "cancelled")
        return
    # Never accept an event ID, attendee list or calendar ID from the client.
    action = events.delete(calendarId="primary", eventId=current["id"], sendUpdates="all")
    action.headers["If-Match"] = current["etag"]
    check.transition(check_id, "invited", "cancelling")
    try:
        action.execute()
    except Exception as exc:
        raise CheckError("Cancellation was not confirmed. Check the event again.") from exc
    if _get_event(events, check.db.latest(), pair):
        raise CheckError("The event is still visible. Check its status again.")
    check.transition(check_id, "cancelling", "cancelled")
