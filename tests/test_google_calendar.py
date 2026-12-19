"""Google Calendar freebusy + book event (mocked Google API)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from engine import Engagement, Prospect, open_storage
from engine.adapters.google_scopes import (
    CALENDAR_EVENTS,
    CALENDAR_FREEBUSY,
    GOOGLE_MAILBOX_SCOPES,
    GMAIL_SEND,
    has_calendar_scopes,
    missing_calendar_scopes,
)
from engine.adapters.gmail_token_store import authorized_user_info_from_credentials
from engine.auth.mailbox_models import Mailbox
from engine.services.google_calendar import (
    CalendarNotConnected,
    GoogleCalendarService,
    format_slots_for_reply,
)


@pytest.fixture
def storage(tmp_path):
    return open_storage(f"sqlite:///{tmp_path / 'gcal.db'}")


@pytest.fixture
def auth_client(tmp_path):
    from cockpit import create_app

    app = create_app(db_url=f"sqlite:///{tmp_path / 'gcal_api.db'}")
    client = TestClient(app, raise_server_exceptions=True)
    r = client.post(
        "/api/auth/signup",
        json={"email": "cal@acme.com", "password": "Password1!", "company_name": "Acme"},
    )
    return client, r.json()


def _mailbox(store, tenant_id: str, *, with_calendar: bool = True) -> Mailbox:
    now = datetime.now(timezone.utc)
    scopes = list(GOOGLE_MAILBOX_SCOPES) if with_calendar else [GMAIL_SEND]
    mb = Mailbox(
        id="mbx_cal",
        tenant_id=tenant_id,
        email_address="seller@gmail.com",
        credentials_json={
            "token": "access",
            "refresh_token": "refresh",
            "token_uri": "https://oauth2.googleapis.com/token",
            "client_id": "cid",
            "client_secret": "csec",
            "scopes": scopes,
        },
        oauth_client_id="cid",
        oauth_client_secret="csec",
        status="active",
        created_at=now,
        updated_at=now,
    )
    store.save_mailbox(mb)
    return mb


def test_has_calendar_scopes_helper():
    assert has_calendar_scopes([CALENDAR_EVENTS, GMAIL_SEND]) is False
    assert missing_calendar_scopes([CALENDAR_EVENTS]) == [CALENDAR_FREEBUSY]
    assert not has_calendar_scopes([CALENDAR_FREEBUSY])
    assert has_calendar_scopes(f"{CALENDAR_EVENTS} {CALENDAR_FREEBUSY}")
    assert has_calendar_scopes(["https://www.googleapis.com/auth/calendar"])
    assert has_calendar_scopes([GMAIL_SEND]) is False
    assert CALENDAR_FREEBUSY in GOOGLE_MAILBOX_SCOPES


def test_status_needs_reconsent_without_calendar_scope(storage):
    store, _, _ = storage
    _mailbox(store, "t1", with_calendar=False)
    status = GoogleCalendarService(store=store, tenant_id="t1").status()
    assert status["connected"] is False
    assert status["needs_reconsent"] is True
    assert status["email"] == "seller@gmail.com"


def test_status_connected_with_calendar_scope(storage):
    store, _, _ = storage
    _mailbox(store, "t1", with_calendar=True)
    status = GoogleCalendarService(store=store, tenant_id="t1").status()
    assert status["connected"] is True
    assert status["email"] == "seller@gmail.com"
    assert CALENDAR_EVENTS in status["scopes"]


@pytest.mark.parametrize("fields", [{}, {"token": "fixture", "expiry": "2020-01-01T00:00:00Z"}])
def test_calendar_scopes_without_usable_credentials_do_not_mean_connected(storage, fields):
    store, _, _ = storage
    m = _mailbox(store, "t1")
    store.save_mailbox(replace(m, credentials_json={"scopes": GOOGLE_MAILBOX_SCOPES, **fields}))
    for mailbox_id in (None, m.id):
        service = GoogleCalendarService(store=store, tenant_id="t1", mailbox_id=mailbox_id)
        assert not service.status()["connected"]
        assert service.status()["needs_reconsent"]
        with pytest.raises(CalendarNotConnected):
            service.resolve_mailbox()


def test_list_free_slots_skips_busy(storage):
    store, _, _ = storage
    _mailbox(store, "t1", with_calendar=True)
    svc = GoogleCalendarService(store=store, tenant_id="t1")

    # Fixed "now": Monday 2026-06-01 12:00 UTC → 08:00 America/New_York
    fixed_now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    busy_start = datetime(2026, 6, 1, 14, 0, tzinfo=timezone.utc)  # 10:00 ET
    busy_end = datetime(2026, 6, 1, 15, 0, tzinfo=timezone.utc)

    fake_service = MagicMock()
    fake_service.freebusy().query().execute.return_value = {
        "calendars": {
            "primary": {
                "busy": [
                    {
                        "start": busy_start.isoformat().replace("+00:00", "Z"),
                        "end": busy_end.isoformat().replace("+00:00", "Z"),
                    }
                ]
            }
        }
    }

    with patch.object(svc, "_credentials", return_value=object()), patch(
        "engine.services.google_calendar._build_calendar_service",
        return_value=fake_service,
    ):
        slots = svc.list_free_slots(
            days=2,
            slot_minutes=30,
            max_slots=6,
            timezone_name="America/New_York",
            now=fixed_now,
        )

    assert slots
    for s in slots:
        # No slot may overlap the busy hour.
        assert not (s.start < busy_end and s.end > busy_start)
    assert format_slots_for_reply(slots[:2])


def test_book_event_creates_meet_and_send_updates(storage):
    store, _, _ = storage
    _mailbox(store, "t1", with_calendar=True)
    svc = GoogleCalendarService(store=store, tenant_id="t1")

    start = datetime.now(timezone.utc) + timedelta(days=1)
    end = start + timedelta(minutes=30)

    insert_mock = MagicMock()
    insert_mock.execute.return_value = {
        "id": "evt_123",
        "htmlLink": "https://calendar.google.com/event?eid=evt_123",
        "hangoutLink": "https://meet.google.com/abc-defg-hij",
        "conferenceData": {
            "entryPoints": [
                {"entryPointType": "video", "uri": "https://meet.google.com/abc-defg-hij"}
            ]
        },
    }
    fake_service = MagicMock()
    fake_service.freebusy().query().execute.return_value = {"calendars": {"primary": {"busy": []}}}
    fake_service.events().insert.return_value = insert_mock

    with patch.object(svc, "_credentials", return_value=object()), patch(
        "engine.services.google_calendar._build_calendar_service",
        return_value=fake_service,
    ):
        booked = svc.book_event(
            prospect_email="prospect@example.com",
            prospect_name="Pat Prospect",
            start_iso=start.isoformat(),
            end_iso=end.isoformat(),
            title="Attainly intro",
            create_meet=True,
        )

    assert booked.event_id == "evt_123"
    assert "meet.google.com" in booked.meet_link
    kwargs = fake_service.events().insert.call_args.kwargs
    assert kwargs["sendUpdates"] == "all"
    assert kwargs["conferenceDataVersion"] == 1
    assert kwargs["body"]["attendees"][0]["email"] == "prospect@example.com"


def test_book_requires_calendar_connection(storage):
    store, _, _ = storage
    svc = GoogleCalendarService(store=store, tenant_id="t1")
    with pytest.raises(CalendarNotConnected):
        svc.book_event(
            prospect_email="a@b.com",
            start_iso="2026-06-02T15:00:00+00:00",
            end_iso="2026-06-02T15:30:00+00:00",
        )


def test_calendar_status_api(auth_client):
    client, tokens = auth_client
    h = {"Authorization": f"Bearer {tokens['access_token']}"}
    r = client.get("/api/calendar/status", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["connected"] is False
    assert "scopes" in body


def test_calendar_connect_start_returns_auth_url(auth_client, monkeypatch):
    client, tokens = auth_client
    h = {"Authorization": f"Bearer {tokens['access_token']}"}
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "env-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "env-client-secret")
    monkeypatch.setenv("AUTOREACH_ENABLE_CONSOLE", "1")
    monkeypatch.delenv("AUTOREACH_PUBLIC_BASE_URL", raising=False)

    r = client.post("/api/calendar/connect/start", json={
        "redirect_uri": "http://127.0.0.1:8765/api/calendar/connect/callback",
    }, headers=h)
    assert r.status_code == 200
    assert "accounts.google.com" in r.json()["authorization_url"]
    assert "calendar.events" in r.json()["authorization_url"] or "calendar" in str(
        r.json().get("scopes", [])
    )


def test_mailboxes_connect_requests_calendar_scope(auth_client, monkeypatch):
    client, tokens = auth_client
    h = {"Authorization": f"Bearer {tokens['access_token']}"}
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "env-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "env-client-secret")
    monkeypatch.setenv("AUTOREACH_ENABLE_CONSOLE", "1")
    monkeypatch.delenv("AUTOREACH_PUBLIC_BASE_URL", raising=False)
    r = client.post("/api/mailboxes/connect/start", json={
        "redirect_uri": "http://127.0.0.1:8765/api/mailboxes/connect/callback",
    }, headers=h)
    assert r.status_code == 200
    # Scope is URL-encoded in the auth URL.
    assert "calendar.events" in r.json()["authorization_url"]


@pytest.fixture
def booking_client(auth_client):
    client, tokens = auth_client
    h = {"Authorization": f"Bearer {tokens['access_token']}"}
    app = client.app
    store = app.state.store
    me = client.get("/api/auth/me", headers=h).json()
    tenant_id = me["tenant_id"]

    _mailbox(store, tenant_id, with_calendar=True)
    now = datetime.now(timezone.utc)
    store.save_engagement(
        Engagement(
            id="eng_1",
            customer_name="Acme",
            offer="Demo",
            icp_description="ICP",
            booking_url="",
        ),
        tenant_id=tenant_id,
    )
    store.save_prospect(
        Prospect(
            id="p_1",
            engagement_id="eng_1",
            email="prospect@example.com",
            full_name="Pat Prospect",
            company="ExCo",
            title="VP",
            status="replied",
            created_at=now,
        )
    )
    from engine.core.types import Reply

    store.save_reply(
        Reply(
            id="r_1",
            engagement_id="eng_1",
            prospect_id="p_1",
            job_id=None,
            snippet="Sure, let's meet next week",
            classification="interested",
            suggested_reply="Happy to book time",
            status="pending",
            received_at=now,
        )
    )

    return client, store, h


def test_inbox_book_meeting_persists_meta(booking_client):
    client, store, h = booking_client
    start = datetime.now(timezone.utc) + timedelta(days=1)
    end = start + timedelta(minutes=30)

    with patch(
        "engine.services.google_calendar.GoogleCalendarService.list_free_slots"
    ) as mock_slots, patch(
        "engine.services.google_calendar.GoogleCalendarService.book_event"
    ) as mock_book:
        from engine.services.google_calendar import BookedEvent, FreeSlot

        mock_slots.return_value = [
            FreeSlot(start=start, end=end, timezone="UTC")
        ]
        mock_book.return_value = BookedEvent(
            event_id="evt_99",
            html_link="https://calendar.google.com/event?eid=evt_99",
            meet_link="https://meet.google.com/xyz-abcd-efg",
            start_iso=start.isoformat(),
            end_iso=end.isoformat(),
        )
        r = client.post("/api/inbox/r_1/book-meeting", json={}, headers=h)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["gcal_event_id"] == "evt_99"
    assert "meet.google.com" in body["meet_link"]

    prospect = store.get_prospect("p_1")
    assert prospect.status == "booked"
    assert prospect.raw["gcal_event_id"] == "evt_99"
    assert prospect.raw["meet_link"]
    assert prospect.raw["meeting_booked_at"]

    inbox = client.get("/api/inbox?campaign_id=eng_1", headers=h)
    assert inbox.status_code == 200
    row = next(x for x in inbox.json() if x["id"] == "r_1")
    assert row["gcal_event_id"] == "evt_99"


@pytest.mark.parametrize("granted", [[GMAIL_SEND, CALENDAR_EVENTS], []])
def test_granted_scopes_override_requested_and_previously_stored_scopes(granted):
    credentials = SimpleNamespace(scopes=GOOGLE_MAILBOX_SCOPES, granted_scopes=granted)
    info = authorized_user_info_from_credentials(credentials, existing={"scopes": GOOGLE_MAILBOX_SCOPES})
    assert info["scopes"] == granted
    assert not has_calendar_scopes(info["scopes"])


@pytest.fixture
def google_api(monkeypatch):
    provider = MagicMock()
    provider.freebusy().query().execute.return_value = {"calendars": {"primary": {"busy": []}}}
    provider.events().insert.return_value.execute.return_value = {"id": "confirmed", "status": "confirmed"}
    monkeypatch.setattr(GoogleCalendarService, "_credentials", lambda *args: object())
    monkeypatch.setattr("engine.services.google_calendar._build_calendar_service", lambda _: provider)
    return provider


def _future_slot():
    start = (datetime.now(timezone.utc) + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
    return {"start_iso": start.isoformat(), "end_iso": (start + timedelta(minutes=30)).isoformat()}


@pytest.mark.parametrize("bad_calendar", [
    {}, {"primary": {}}, {"primary": {"busy": None}},
    {"primary": {"busy": [], "errors": [{"reason": "notFound"}]}},
    {"primary": {"busy": [{"start": "invalid", "end": "2028-05-03T14:00:00Z"}]}},
    {"primary": {"busy": [{"start": "2028-05-03T14:00:00Z", "end": "2028-05-03T12:00:00Z"}]}},
])
def test_unknown_availability_blocks_suggestions_and_invites(booking_client, google_api, bad_calendar):
    client, store, h = booking_client
    google_api.freebusy().query().execute.return_value = {"calendars": bad_calendar}
    assert client.get("/api/calendar/freebusy", headers=h).status_code == 502
    response = client.post("/api/inbox/r_1/book-meeting", json=_future_slot(), headers=h)
    assert response.status_code == 502
    google_api.events().insert.assert_not_called()
    assert not list(store.list_meetings("eng_1"))
    assert store.claim_booking("p_1", "r_1")  # A read failure is safe to retry.


def test_slot_is_rechecked_and_an_explicit_mailbox_is_preserved(booking_client, google_api):
    client, store, h = booking_client
    original = store.get_mailbox("mbx_cal")
    store.save_mailbox(replace(original, id="mbx_second", email_address="second@example.test"))
    availability = client.get("/api/calendar/freebusy?mailbox_id=mbx_second", headers=h).json()
    assert (availability["mailbox_id"], availability["email"]) == ("mbx_second", "second@example.test")
    slot = availability["slots"][0]
    busy = [{"start": slot["start_iso"], "end": slot["end_iso"]}]
    google_api.freebusy().query().execute.return_value = {"calendars": {"primary": {"busy": busy}}}
    r = client.post("/api/inbox/r_1/book-meeting", json={**slot, "mailbox_id": "mbx_second"}, headers=h)
    assert r.status_code == 409 and "busy" in r.json()["detail"]
    google_api.events().insert.assert_not_called()


def test_invalid_time_inputs_return_400_without_insert(booking_client, google_api):
    client, _, h = booking_client
    for invalid in [
        {"start_iso": "not a date"},
        {"start_iso": "2020-01-01T11:00:00Z"},
        {"start_iso": "2030-03-10T02:30:00", "timezone": "America/New_York"},
        {"start_iso": "2030-11-03T01:30:00", "timezone": "America/New_York"},
        {**_future_slot(), "timezone": "Not/A_Zone"},
        {"end_iso": "2030-01-01T11:00:00Z"},
    ]:
        r = client.post("/api/inbox/r_1/book-meeting", json=invalid, headers=h)
        assert r.status_code == 400, r.text
    google_api.events().insert.assert_not_called()


def test_two_routes_share_one_booking_claim_and_resume_idempotently(booking_client, google_api):
    client, store, h = booking_client
    entered, resume = Event(), Event()
    slot = _future_slot()
    linked = {
        **slot, "prospect_email": "prospect@example.com", "campaign_id": "eng_1",
        "prospect_id": "p_1", "reply_id": "r_1",
    }

    def insert(**kwargs):
        entered.set()
        assert resume.wait(timeout=10)
        return SimpleNamespace(execute=lambda: {"id": kwargs["body"]["id"], "status": "confirmed"})

    google_api.events().insert.side_effect = insert
    path = "/api/inbox/r_1/book-meeting"
    with ThreadPoolExecutor(max_workers=4) as pool:
        initial = pool.submit(client.post, path, json=slot, headers=h)
        try:
            assert entered.wait(timeout=10)
            duplicates = [pool.submit(client.post, path, json=slot, headers=h) for _ in range(2)]
            duplicates.append(pool.submit(client.post, "/api/calendar/book", json=linked, headers=h))
            assert all(record.result(timeout=5).status_code == 409 for record in duplicates)
        finally:
            resume.set()
        response = initial.result()
    assert response.status_code == 200, response.text
    replay = client.post("/api/calendar/book", json=linked, headers=h)
    assert replay.json()["already_booked"]
    assert replay.json()["meeting_id"] == response.json()["meeting_id"]
    assert replay.json()["event_id"] == response.json()["event_id"]
    assert len(list(store.list_meetings("eng_1"))) == 1
    assert google_api.events().insert.call_count == 1
    event = google_api.events().insert.call_args.kwargs["body"]
    assert event["id"] == response.json()["event_id"]
    assert "classification" not in event["description"]


@pytest.mark.parametrize("outcome", [TimeoutError(), {}, {"id": "", "status": "cancelled"}])
def test_ambiguous_insert_prevents_blind_retry(booking_client, google_api, outcome):
    client, store, h = booking_client
    google_api.events().insert.return_value.execute.side_effect = [outcome]
    path = "/api/inbox/r_1/book-meeting"
    slot = _future_slot()
    first = client.post(path, json=slot, headers=h)
    assert first.status_code == 502 and "Check Calendar event" in first.json()["detail"]
    assert client.post(path, json=slot, headers=h).status_code == 409
    assert not list(store.list_meetings("eng_1"))
    assert google_api.events().insert.call_count == 1


def test_provider_rejection_releases_claim_and_reuses_event_id(booking_client, google_api):
    client, _, h = booking_client
    rejection = RuntimeError()
    rejection.resp = SimpleNamespace(status=429)
    google_api.events().insert.return_value.execute.side_effect = [rejection, {"id": "confirmed"}]
    path = "/api/inbox/r_1/book-meeting"
    slot = _future_slot()
    assert client.post(path, json=slot, headers=h).status_code == 502
    assert client.post(path, json=slot, headers=h).status_code == 200
    inserts = google_api.events().insert.call_args_list
    assert len(inserts) == 2
    assert inserts[0].kwargs["body"]["id"] == inserts[1].kwargs["body"]["id"]


def test_booking_validates_campaign_recipient_and_interest_before_provider(booking_client, google_api):
    client, store, h = booking_client
    linked = {
        **_future_slot(), "prospect_email": "prospect@example.com", "campaign_id": "eng_1",
        "prospect_id": "p_1", "reply_id": "r_1",
    }
    for fields in [{"campaign_id": "absent"}, {"reply_id": "other"}, {"prospect_email": "other@example.test"}]:
        result = client.post("/api/calendar/book", json={**linked, **fields}, headers=h)
        assert result.status_code in (400, 404)
    store.save_reply(replace(store.get_reply("r_1"), classification="objection"))
    assert client.post("/api/inbox/r_1/book-meeting", json=_future_slot(), headers=h).status_code == 400
    store.save_reply(replace(store.get_reply("r_1"), classification="interested"))
    store.suppress_address("eng_1", "prospect@example.com")
    assert client.post("/api/calendar/book", json=linked, headers=h).status_code == 409
    google_api.events().insert.assert_not_called()
    google_api.freebusy().query().execute.assert_not_called()


@pytest.mark.parametrize(("identity", "grants", "paused", "expected"), [
    (None, GOOGLE_MAILBOX_SCOPES, False, 502),
    ("someone-else@example.test", GOOGLE_MAILBOX_SCOPES, False, 409),
    ("seller@gmail.com", [GMAIL_SEND, CALENDAR_EVENTS], False, 400),
    ("seller@gmail.com", GOOGLE_MAILBOX_SCOPES, True, 409),
    ("seller@gmail.com", GOOGLE_MAILBOX_SCOPES, False, 200),
])
def test_calendar_connection_keeps_the_selected_account_and_actual_grants(
    booking_client, monkeypatch, identity, grants, paused, expected,
):
    client, store, h = booking_client
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client-id.example.test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "fixture")
    monkeypatch.setenv("AUTOREACH_ENABLE_CONSOLE", "1")
    initial = client.post("/api/calendar/connect/start", json={"mailbox_id": "mbx_cal"}, headers=h)
    assert initial.status_code == 200, initial.text
    if paused:
        store.update_mailbox_status("mbx_cal", status="paused")
    before = store.get_mailbox("mbx_cal")
    fake = SimpleNamespace(
        credentials=SimpleNamespace(scopes=GOOGLE_MAILBOX_SCOPES, granted_scopes=grants,
                                    token="fixture-access", refresh_token="fixture-refresh"),
        fetch_token=lambda **kwargs: None,
    )
    monkeypatch.setattr("google_auth_oauthlib.flow.Flow.from_client_config", lambda *a, **kw: fake)
    monkeypatch.setattr("cockpit.api.calendar._discover_email", lambda *a: identity)
    response = client.get("/api/calendar/connect/callback", params={"state": initial.json()["state"], "code": "test"})
    assert response.status_code == expected, response.text
    after = store.get_mailbox("mbx_cal")
    assert after.email_address == before.email_address and after.status == before.status
    if expected != 200:
        assert after.credentials_json == before.credentials_json
    else:
        assert after.credentials_json["scopes"] == list(grants)


def test_missing_mailbox_identity_does_not_create_placeholder(auth_client, monkeypatch):
    client, tokens = auth_client
    h = {"Authorization": f"Bearer {tokens['access_token']}"}
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client-id.example.test")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "fixture")
    monkeypatch.setenv("AUTOREACH_ENABLE_CONSOLE", "1")
    initial = client.post("/api/mailboxes/connect/start", json={}, headers=h)
    assert initial.status_code == 200, initial.text
    fake = SimpleNamespace(credentials=object(), fetch_token=lambda **kwargs: None)
    monkeypatch.setattr("cockpit.api.mailboxes._google_flow", lambda **kw: fake)
    monkeypatch.setattr("cockpit.api.mailboxes._discover_email", lambda *a: None)
    response = client.get(
        "/api/mailboxes/connect/callback", params={"state": initial.json()["state"], "code": "test"},
        follow_redirects=False,
    )
    assert "account_email_unavailable" in response.headers["location"]
    assert client.get("/api/mailboxes", headers=h).json() == []


def test_cancelled_local_booking_is_not_a_confirmation(booking_client, google_api):
    client, store, h = booking_client
    slot = _future_slot()
    r = client.post("/api/inbox/r_1/book-meeting", json=slot, headers=h)
    assert r.status_code == 200, r.text
    meeting = store.get_meeting(r.json()["meeting_id"])
    store.save_meeting(replace(meeting, status="cancelled"))
    assert client.post("/api/inbox/r_1/book-meeting", json=slot, headers=h).status_code == 409
    assert google_api.events().insert.call_count == 1
