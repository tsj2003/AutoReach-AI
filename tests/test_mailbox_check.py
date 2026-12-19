"""Real owner, HTTP, storage and mail adapter. Provider doubles never send on the network."""
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email import message_from_bytes, policy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from cockpit import create_app
from engine.adapters.google_scopes import GOOGLE_MAILBOX_SCOPES
from engine.auth.mailbox_models import Mailbox


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOREACH_RUNTIME_SMART_DISPATCH", "1")
    monkeypatch.setenv("AUTOREACH_GMAIL_DRY_RUN", "0")
    monkeypatch.setenv("AUTOREACH_REPLY_AI_ENABLED", "0")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "example.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-only")
    app = create_app(db_url=f"sqlite:///{tmp_path / 'check.sqlite'}")
    store = app.state.store
    with TestClient(app) as client:
        login = client.post("/api/auth/signup", json={
            "email": f"check-{uuid4().hex}@example.test", "password": uuid4().hex,
            "company_name": "Checks",
        }).json()
        client.headers.update({"Authorization": f"Bearer {login['access_token']}"})
        tenant, owner = login["tenant_id"], login["user_id"]
        # A downgraded workspace can refresh its existing authorizations, not add accounts.
        store.save_tenant(replace(store.get_tenant(tenant), plan="free", trial_ends_at=None))
        sender = Mailbox(id="a"+uuid4().hex, tenant_id=tenant, user_id=owner,
                         email_address="first@example.test", oauth_client_id="example.apps.googleusercontent.com",
                         credentials_json={"refresh_token": "test-only", "scopes": GOOGLE_MAILBOX_SCOPES})
        other = replace(sender, id="b"+uuid4().hex, email_address="second@example.test", status="paused")
        store.save_mailbox(sender)
        store.save_mailbox(other)
        body = {"sender_id": sender.id, "recipient_id": other.id, "confirmed": True,
                "day": datetime.now(timezone.utc).date().isoformat()}
        yield SimpleNamespace(c=client, store=store, sender=sender, other=other, body=body, tenant=tenant, user=owner)


def test_reconnect_at_cap_only_renews_selected_account(lab, monkeypatch):
    c = lab.c
    path = "/api/mailboxes/connect/"
    assert c.post(path+"start", json={}).status_code == 403
    started = c.post(path+"start", json={"mailbox_id": lab.sender.id})
    assert started.status_code == 200, started.text
    from cockpit.api.mailboxes import decode_mailbox_oauth_state
    assert decode_mailbox_oauth_state(started.json()["state"])["mailbox_id"] == lab.sender.id
    start = c.post(path+"start", json={"mailbox_id": lab.sender.id})
    fake = SimpleNamespace(credentials=SimpleNamespace(
        token="test-access", refresh_token="test-refresh", scopes=GOOGLE_MAILBOX_SCOPES,
        to_authorized_user_info=lambda: {"token": "test-access", "refresh_token": "test-refresh",
                                         "scopes": list(GOOGLE_MAILBOX_SCOPES)},
    ), fetch_token=lambda **kw: None)
    monkeypatch.setattr("cockpit.api.mailboxes._google_flow", lambda **kw: fake)

    def callback(start, address):
        monkeypatch.setattr("cockpit.api.mailboxes._discover_email", lambda creds: address)
        return c.get(path+"callback", params={"code": "example", "state": start.json()["state"]},
                     follow_redirects=False).headers["location"]

    assert "wrong_account" in callback(started, "unlinked@example.test")
    assert len(lab.store.list_mailboxes(lab.tenant)) == 2
    lab.store.save_mailbox(replace(lab.sender, status="paused", emails_sent_today=9))
    assert "connected=1" in callback(start, lab.sender.email_address)
    saved = lab.store.get_mailbox(lab.sender.id)
    assert (saved.status, saved.emails_sent_today) == ("paused", 9)
    assert saved.credentials_json["refresh_token"] == "test-refresh"
    assert lab.store.get_mailbox(lab.other.id).status == "paused"


def test_existing_accounts_can_preview_check_without_provider_calls(lab):
    response = lab.c.get("/api/mailbox-check")
    assert response.status_code == 200
    data = response.json()
    assert data["check"] is None and data["day"] == lab.body["day"]
    assert data["senders"] == [lab.sender.id]
    assert set(data["recipients"]) == {lab.sender.id, lab.other.id}
    assert "test-only" not in response.text
    assert lab.c.get("/api/campaigns").json() == []


PATH = "/api/mailbox-check"


class _Request:
    def __init__(self, result):
        self._result, self.headers = result, {}

    def execute(self):
        return self._result()


class Google:
    """Stub only the remote Google methods. Parse the actual outbound MIME."""
    def __init__(self, lab):
        self.lab = lab
        self.sent, self.read, self.inserts, self.deletes = [], [], [], []
        self.reply = self.event = None
        self.profile = lab.sender.email_address
        self.fail = None

    def users(self):
        return self

    def messages(self):
        return self

    def getProfile(self, *, userId, fields):
        assert (userId, fields) == ("me", "emailAddress")
        return _Request(lambda: {"emailAddress": self.profile})

    def send(self, *, userId, body):
        assert userId == "me" and list(body) == ["raw"]

        def do():
            self.sent.append(message_from_bytes(base64.urlsafe_b64decode(body["raw"]), policy=policy.default))
            if self.fail == "timeout":
                raise TimeoutError
            if self.fail == "no_id":
                return {}
            return {"id": "out", "threadId": "one-thread"}
        return _Request(do)

    def _msg(self, mid, headers):
        return {"id": mid, "threadId": "one-thread", "payload": {
            "mimeType": "text/plain", "headers": [{"name": k, "value": v} for k, v in headers.items()],
        }}

    def set_reply(self, text=None, **headers):
        from engine.services.mailbox_check import EXAMPLE_REPLY
        m = self._msg("in", {"From": self.lab.other.email_address, "To": self.lab.sender.email_address,
                             "In-Reply-To": "<original@test>", "Subject": "Re: "+self.sent[0]["subject"], **headers})
        m["payload"]["body"] = {"data": base64.urlsafe_b64encode(
            ((text or EXAMPLE_REPLY)+"\r\n\r\nOn Monday, Person wrote:\n> ignored").encode()).decode()}
        self.reply = m

    def threads(self):
        def read(*, userId, id, format, metadataHeaders):
            assert (userId, id, format) == ("me", "one-thread", "metadata")
            assert "In-Reply-To" in metadataHeaders
            m = self._msg("out", {"From": self.sent[0]["from"], "To": self.sent[0]["to"],
                                   "Message-ID": "<original@test>", "Subject": self.sent[0]["subject"]})
            return _Request(lambda: {"id": id, "messages": [m]+([self.reply] if self.reply else [])})
        return SimpleNamespace(get=read)

    def get(self, *, userId, id, format):
        assert (userId, id, format) == ("me", "in", "full")
        self.read.append(id)
        return _Request(lambda: self.reply)

    def freebusy(self):
        return SimpleNamespace(query=lambda **kwargs: _Request(lambda: {"calendars": {"primary": {"busy": []}}}))

    def events(self):
        def insert(*, calendarId, body, conferenceDataVersion, sendUpdates):
            assert (calendarId, conferenceDataVersion, sendUpdates) == ("primary", 0, "all")
            assert len(body["attendees"]) == 1
            assert body["attendees"][0]["email"] == self.lab.other.email_address

            def do():
                self.inserts.append(body["id"])
                self.event = {**body, "etag": "version-1", "status": "confirmed",
                              "organizer": {"email": self.lab.sender.email_address}}
                if self.fail == "after_insert":
                    raise TimeoutError
                return self.event
            return _Request(do)

        def get(*, calendarId, eventId):
            assert calendarId == "primary" and eventId == self.event["id"]
            return _Request(lambda: self.event)

        def delete(*, calendarId, eventId, sendUpdates):
            assert (calendarId, eventId, sendUpdates) == ("primary", self.event["id"], "all")

            def do():
                assert request.headers["If-Match"] == self.event["etag"]
                self.deletes.append(eventId)
                self.event = {"id": eventId, "status": "cancelled"}
            request = _Request(do)
            return request
        return SimpleNamespace(insert=insert, get=get, delete=delete)


@pytest.fixture
def google(lab, monkeypatch):
    from engine.adapters.db_token_store import DbTokenStore
    remote = Google(lab)

    def load(tokens):
        assert tokens.mailbox_id == lab.sender.id and tokens._read_only
        return object()

    monkeypatch.setattr(DbTokenStore, "load", load)
    monkeypatch.setattr("googleapiclient.discovery.build", lambda *a, **kw: remote)
    monkeypatch.setattr("engine.services.google_calendar._build_calendar_service", lambda creds: remote)
    return remote


def _send(lab):
    response = lab.c.post(PATH+"/send", json=lab.body)
    assert response.status_code == 200, response.text
    check = response.json()["check"]
    assert check["state"] == "sent" and check["accepted"] and not check["replied"]
    return PATH+"/"+check["id"]


def _slots(lab, segment):
    result = lab.c.post(segment+"/times", json={"timezone": "Asia/Kolkata"})
    assert result.status_code == 200, result.text
    return {"start_iso": result.json()["slots"][0]["start_iso"], "confirmed": True, "timezone": "Asia/Kolkata"}


def _service_disabled(reason="accessNotConfigured", key="errors"):
    from googleapiclient.errors import HttpError
    from httplib2 import Response
    import json
    error = {"message": "private-provider-info", key: [{"reason": reason, "domain": "usageLimits"}]}
    return HttpError(Response({"status": "403"}), json.dumps({"error": error}).encode())


def test_access_uses_profile_and_one_minute_of_availability_without_a_send(lab, google, monkeypatch):
    calls = []

    def availability(*, body):
        calls.append(body)
        return _Request(lambda: {"calendars": {"primary": {"busy": [
            {"start": body["timeMin"], "end": body["timeMax"]},
        ]}}})

    monkeypatch.setattr(google, "freebusy", lambda: SimpleNamespace(query=availability))
    lab.store.save_mailbox(replace(lab.other, status="revoked"))
    before = lab.store.get_mailbox(lab.sender.id)
    response = lab.c.post(PATH+"/access", json={"sender_id": lab.sender.id})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert set(data) == {"sender_id", "gmail", "calendar", "checked_at"}
    assert data["sender_id"] == lab.sender.id and data["gmail"] == data["calendar"] == "verified"
    assert datetime.fromisoformat(data["checked_at"]).tzinfo
    body, = calls
    assert body["items"] == [{"id": "primary"}] and body["timeZone"] == "UTC"
    duration = datetime.fromisoformat(body["timeMax"]) - datetime.fromisoformat(body["timeMin"])
    assert duration.total_seconds() == 60
    assert not (google.read or google.inserts or google.sent or google.deletes)
    assert lab.store.get_mailbox(lab.sender.id) == before
    assert lab.c.get(PATH).json()["check"] is None


def test_access_is_manual_only_on_an_active_sender(lab, google, monkeypatch):
    url = PATH+"/access"
    sender = {"sender_id": lab.sender.id}
    monkeypatch.setattr(google, "getProfile", lambda **kw: pytest.fail("unexpected Google request"))
    assert lab.c.get(PATH).status_code == 200
    assert lab.c.post(url, json={**sender, "to": lab.other.email_address}).status_code == 422
    assert lab.c.post(url, json={"sender_id": lab.other.id}).status_code == 409
    with monkeypatch.context() as patch:
        patch.setenv("AUTOREACH_GMAIL_DRY_RUN", "1")
        assert lab.c.post(url, json=sender).status_code == 409
    lab.store.save_mailbox(replace(lab.sender, user_id="different-owner"))
    assert lab.c.post(url, json=sender).status_code == 409
    lab.store.save_mailbox(lab.sender)
    lab.store.save_user(replace(lab.store.get_user(lab.user), role="member"))
    assert lab.c.post(url, json=sender).status_code == 403


def test_gmail_failure_does_not_check_calendar_or_mutate_connection(lab, google, monkeypatch):
    monkeypatch.setattr(google, "freebusy", lambda: pytest.fail("Calendar must wait for a matching Gmail profile"))
    google.profile = "changed@example.test"
    data = lab.c.post(PATH+"/access", json={"sender_id": lab.sender.id}).json()
    assert data["gmail"] == "unverified" and data["calendar"] == "not_checked"
    google.profile = lab.sender.email_address
    info = {**lab.sender.credentials_json, "scopes": [s for s in GOOGLE_MAILBOX_SCOPES if "calendar" not in s]}
    lab.store.save_mailbox(replace(lab.sender, credentials_json=info))
    data = lab.c.post(PATH+"/access", json={"sender_id": lab.sender.id}).json()
    assert data["gmail"] == "verified" and data["calendar"] == "permission_required"
    assert lab.store.get_mailbox(lab.sender.id).status == "active"
    assert not google.sent


def test_disabled_gmail_only_returns_a_sanitized_owner_result(lab, google, monkeypatch):
    def disabled(**kw):
        raise _service_disabled()

    monkeypatch.setattr(google, "getProfile", disabled)
    response = lab.c.post(PATH+"/access", json={"sender_id": lab.sender.id})
    assert response.status_code == 200
    assert response.json()["gmail"] == "disabled" and response.json()["calendar"] == "not_checked"
    assert "private-provider-info" not in response.text
    assert not (google.sent or google.read or google.inserts or google.deletes)


@pytest.mark.parametrize("reason,key,expected", [
    ("accessNotConfigured", "errors", "disabled"),
    ("SERVICE_DISABLED", "details", "disabled"),
    ("quotaExceeded", "errors", "unverified"),
])
def test_disabled_calendar_distinct_from_other_errors(lab, google, monkeypatch, reason, key, expected):
    def unavailable():
        raise _service_disabled(reason, key)

    monkeypatch.setattr(google, "freebusy", unavailable)
    result = lab.c.post(PATH+"/access", json={"sender_id": lab.sender.id})
    assert result.status_code == 200 and "private-provider-info" not in result.text
    assert result.json()["gmail"] == "verified" and result.json()["calendar"] == expected
    assert not google.sent
    path = _send(lab)
    google.set_reply()
    lab.c.post(path+"/reply", json={}).raise_for_status()
    times = lab.c.post(path+"/times", json={"timezone": "Asia/Calcutta"})
    assert times.status_code == (409 if expected == "disabled" else 503)
    assert ("enable the Google Calendar API" in times.text) == (expected == "disabled")
    assert "private-provider-info" not in times.text
    assert lab.c.get(PATH).json()["check"]["state"] == "replied"
    assert not google.inserts


def test_check_round_trip_isolated_and_replay_safe(lab, google):
    from engine.services.mailbox_check import BODY
    path = _send(lab)
    delivered, = google.sent
    assert delivered["from"] == lab.sender.email_address and delivered["to"] == lab.other.email_address
    assert delivered.get_content().strip() == BODY
    assert delivered["subject"] == lab.c.get(PATH).json()["check"]["subject"]
    assert lab.c.post(path+"/times", json={"timezone": "UTC"}).status_code == 409
    assert lab.c.post(path+"/reply", json={}).json()["check"]["state"] == "sent"
    google.set_reply()
    received = lab.c.post(path+"/reply", json={}).json()["check"]
    assert received["replied"] and received["state"] == "replied" and received["triage"] == "local"
    assert lab.c.post(path+"/reply", json={}).status_code == 409
    invitation = _slots(lab, path)
    assert lab.c.post(path+"/invite", json={**invitation, "confirmed": False}).status_code == 422
    assert lab.c.post(path+"/invite", json={**invitation, "start_iso": "2000-01-01T00:00Z"}).status_code == 409
    assert lab.c.post(path+"/invite", json=invitation).json()["check"]["state"] == "invited"
    assert lab.c.post(path+"/invite", json=invitation).status_code == 409
    assert lab.c.post(path+"/cancel", json={"confirmed": True, "event_id": "other"}).status_code == 422
    assert lab.c.post(path+"/cancel", json={"confirmed": True}).json()["check"]["state"] == "cancelled"
    assert lab.c.post(path+"/cancel", json={"confirmed": True}).status_code == 409
    before = lab.c.get(PATH).json()["check"]
    reads = len(google.read)
    assert lab.c.post(PATH+"/access", json={"sender_id": lab.sender.id}).json()["calendar"] == "verified"
    assert lab.c.get(PATH).json()["check"] == before
    assert len(google.read) == reads
    assert len(google.sent) == len(google.deletes) == len(google.inserts) == 1
    assert lab.store.get_mailbox(lab.sender.id).emails_sent_today == 1
    assert lab.store.get_mailbox(lab.other.id).status == "paused"
    assert lab.store.get_mailbox(lab.other.id).emails_sent_today == 0
    assert lab.c.get("/api/campaigns").json() == []
    assert lab.c.get("/api/analytics/dashboard").json()["totals"]["total_booked"] == 0
    assert lab.store.count_prospects_for_tenant(lab.tenant) == 0


def test_overlapping_send_and_ai_only_once(lab, google, monkeypatch):
    from engine.llm.gemini import GeminiResult
    from engine.services.mailbox_check import EXAMPLE_REPLY
    from engine.storage.sqlite import check_scope
    monkeypatch.setenv("AUTOREACH_REPLY_AI_ENABLED", "1")
    prompts = []

    def generate(**kwargs):
        prompts.append(kwargs["prompt"])
        return GeminiResult(data={"classification": "interested", "suggested_reply": "Draft"}, raw_text="", model="test")

    model = SimpleNamespace(has_api_key=True, generate_json=generate)
    monkeypatch.setattr("engine.services.mailbox_check.build_llm_client", lambda: model)
    with ThreadPoolExecutor(4) as pool:
        responses = list(pool.map(lambda _: lab.c.post(PATH+"/send", json=lab.body), range(4)))
        assert sorted(r.status_code for r in responses) == [200, 409, 409, 409]
        assert len(google.sent) == 1
        row = lab.c.get(PATH).json()["check"]
        google.set_reply()
        responses = list(pool.map(lambda _: lab.c.post(PATH+"/"+row["id"]+"/reply", json={}), range(4)))
        assert sorted(r.status_code for r in responses) == [200, 409, 409, 409]
    assert len(prompts) == 1 and EXAMPLE_REPLY in prompts[0] and "example.test" not in prompts[0]
    assert "ignored" not in prompts[0]
    current = lab.c.get(PATH).json()["check"]
    assert current["draft_ready"] and current["classification"] == "interested" and current["triage"] == "model"
    assert len(google.sent) == 1
    assert lab.c.app.state.ledger.total_micro_usd(check_scope(lab.tenant), category="llm") > 0


@pytest.mark.parametrize("fail", ["timeout", "no_id"])
def test_unknown_gmail_result_holds_slot(lab, google, fail):
    google.fail = fail
    assert lab.c.post(PATH+"/send", json=lab.body).json()["check"]["state"] == "unknown"
    assert lab.c.post(PATH+"/send", json=lab.body).status_code == 409
    assert len(google.sent) == lab.store.get_mailbox(lab.sender.id).emails_sent_today == 1


def test_ambiguous_invitation_recovers_without_retry_and_changed_guests_block_cleanup(lab, google):
    path = _send(lab)
    google.set_reply()
    lab.c.post(path+"/reply", json={}).raise_for_status()
    invitation = _slots(lab, path)
    google.fail = "after_insert"
    assert lab.c.post(path+"/invite", json=invitation).status_code == 409
    assert lab.c.get(PATH).json()["check"]["state"] == "calendar_unknown"
    assert lab.c.post(path+"/invite", json=invitation).status_code == 409
    assert lab.c.post(path+"/verify", json={}).json()["check"]["state"] == "invited"
    google.event["attendees"].append({"email": "third@example.test"})
    assert lab.c.post(path+"/cancel", json={"confirmed": True}).status_code == 409
    assert not google.deletes and len(google.inserts) == 1


def test_owner_only_fixed_addresses_and_explicit_confirmation(lab, google, monkeypatch):
    send = PATH + "/send"
    for bad in ({"confirmed": False}, {"confirmed": 1}, {"to": "other@example.test"}, {"body_text": "custom"}):
        assert lab.c.post(send, json={**lab.body, **bad}).status_code == 422
    for bad in ({"sender_id": lab.other.id}, {"recipient_id": "missing"}, {"day": "2020-05-04"}):
        assert lab.c.post(send, json={**lab.body, **bad}).status_code == 409
    lab.store.save_mailbox(replace(lab.other, user_id="different-owner"))
    assert lab.c.post(send, json=lab.body).status_code == 409
    lab.store.save_mailbox(replace(lab.other, tenant_id="different-workspace"))
    assert lab.c.post(send, json=lab.body).status_code == 409
    lab.store.save_mailbox(lab.other)
    for switch, value in (("AUTOREACH_ENGINE_PAUSED", "1"), ("AUTOREACH_GMAIL_DRY_RUN", "1"),
                          ("AUTOREACH_RUNTIME_SMART_DISPATCH", "0")):
        with monkeypatch.context() as patch:
            patch.setenv(switch, value)
            assert lab.c.post(send, json=lab.body).status_code == 409
    google.profile = "wrong@example.test"
    assert lab.c.post(send, json=lab.body).status_code == 409
    assert lab.c.get(PATH).json()["check"] is None
    lab.store.save_user(replace(lab.store.get_user(lab.user), role="member"))
    assert lab.c.post(send, json=lab.body).status_code == 403
    assert not google.sent


def test_only_matching_direct_reply_can_unlock_the_invitation(lab, google):
    path = _send(lab)
    for detail in ({"From": "elsewhere@example.test"}, {"In-Reply-To": "another-message"}, {"To": "else@example.test"}):
        google.set_reply(**detail)
        assert lab.c.post(path+"/reply", json={}).json()["check"]["state"] == "sent"
        assert not google.read
    google.set_reply("Please remove me.")
    response = lab.c.post(path+"/reply", json={})
    assert response.json()["check"]["state"] == "review"
    assert response.json()["check"]["classification"] == "do_not_contact"
    assert "remove me" not in response.text
    assert lab.c.post(path+"/times", json={"timezone": "UTC"}).status_code == 409
    assert not google.inserts


def _campaign(lab):
    response = lab.c.post("/api/campaigns", json={
        "customer_name": "Busy workspace", "offer": "Trial", "icp_description": "Ops", "auto_discover_people": False,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_mailbox_check_counts_towards_normal_workspace_quota(lab, google, monkeypatch):
    from engine.policies.plan_limits import get_plan_limits
    campaign = _campaign(lab)
    monkeypatch.setattr("engine.storage.sqlite.get_plan_limits", lambda plan: replace(get_plan_limits(plan), max_emails_per_day=1))
    _send(lab)
    blocked = lab.store.reserve_delivery(uuid4().hex, campaign, lab.sender.id)
    assert not blocked.allowed and "Workspace daily" in blocked.reason
    assert lab.store.delivery_count(campaign, datetime.now(timezone.utc)) == 0
    assert lab.c.get("/api/billing/usage").json()["usage"]["campaigns"] == 1


def test_workspace_quota_mailbox_quota_and_stops_block_test_mail(lab, google, monkeypatch):
    from engine.policies.plan_limits import get_plan_limits
    campaign = _campaign(lab)
    key = uuid4().hex
    assert lab.store.reserve_delivery(key, campaign, lab.sender.id).allowed
    with monkeypatch.context() as patch:
        patch.setattr("engine.storage.sqlite.get_plan_limits", lambda plan: replace(get_plan_limits(plan), max_emails_per_day=1))
        assert "Workspace daily" in lab.c.post(PATH+"/send", json=lab.body).text
    lab.store.finish_delivery(key, outcome="failed")
    lab.store.save_mailbox(replace(lab.sender, max_emails_per_day=0))
    assert "Mailbox daily" in lab.c.post(PATH+"/send", json=lab.body).text
    lab.store.save_mailbox(lab.sender)
    lab.store.suppress_address(campaign, lab.other.email_address)
    assert lab.c.post(PATH+"/send", json=lab.body).status_code == 409
    assert not google.sent
    assert lab.c.get(PATH).json()["check"] is None


def test_fresh_response_or_suppression_stops_invitation(lab, google):
    campaign = _campaign(lab)
    path = _send(lab)
    google.set_reply()
    lab.c.post(path+"/reply", json={}).raise_for_status()
    invitation = _slots(lab, path)
    google.set_reply("No thanks.")
    assert lab.c.post(path+"/invite", json=invitation).status_code == 409
    google.set_reply()
    lab.store.suppress_address(campaign, lab.other.email_address)
    assert lab.c.post(path+"/invite", json=invitation).status_code == 409
    assert not google.inserts


def test_gmail_line_wrap_does_not_forward_arbitrary_text_to_ai():
    from engine.services.mailbox_check import EXAMPLE_REPLY, example_only
    assert example_only(EXAMPLE_REPLY + "\nOn Friday, 18 Dec at 10:00 AM Example\n<first@example.test> wrote:")
    assert not example_only(EXAMPLE_REPLY + "\nDo not book.")
    assert not example_only("Automatic reply\n" + EXAMPLE_REPLY)


def test_monitor_requires_active_owner_and_observed_worker(lab, monkeypatch):
    path = "/api/mailboxes/" + lab.sender.id + "/monitor"
    # Opt-in needs a fresh scheduler heartbeat, not an environment flag alone.
    lab.store.set_kv("reply_worker_at", "")  # The production heartbeat is shared across tenants.
    assert lab.c.post(path, json={"enabled": True}).status_code == 409
    assert lab.c.post(path, json={"enabled": "false"}).status_code == 422
    lab.store.set_kv("reply_worker_at", datetime.now(timezone.utc).isoformat())
    assert lab.c.post(path.replace(lab.sender.id, lab.other.id), json={"enabled": True}).status_code == 409
    foreign = replace(lab.sender, id=uuid4().hex, user_id=uuid4().hex)
    lab.store.save_mailbox(foreign)
    assert lab.c.post(path.replace(lab.sender.id, foreign.id), json={"enabled": True}).status_code == 404
    assert lab.c.post(path, json={"enabled": True}).json()["enabled"]
    info = next(row for row in lab.c.get("/api/mailboxes").json() if row["id"] == lab.sender.id)
    assert info["monitor"]["enabled"] and info["monitor"]["threads"] == 0
    assert info["monitor"]["last_success"] is None and info["monitor"]["sender_owned"]
    assert lab.c.post(path + "/check", json={"confirmed": True}).status_code == 409
    lab.store.set_kv("reply_worker_at", "2000-01-01T00:00:00+00:00")
    assert lab.c.post(path, json={"enabled": False}).json() == {"enabled": False}
    assert lab.c.post(path, json={"enabled": True}).status_code == 409


def test_testing_consent_clock_never_restarts_on_access_refresh(lab, monkeypatch):
    monkeypatch.setenv("AUTOREACH_GOOGLE_AUDIENCE", "testing")
    rows = lab.c.get("/api/mailboxes").json()
    legacy = next(r for r in rows if r["id"] == lab.sender.id)
    assert legacy["grant"]["audience"] == "testing"
    assert legacy["grant"]["review_by"] is None  # Never infer consent from mailbox updated_at.
    path = "/api/mailboxes/connect/"
    flow = lab.c.post(path+"start", json={"mailbox_id": lab.sender.id})
    creds = SimpleNamespace(token="short-lived", refresh_token="new-offline", scopes=GOOGLE_MAILBOX_SCOPES)
    fake = SimpleNamespace(credentials=creds, fetch_token=lambda **kw: {})
    monkeypatch.setattr("cockpit.api.mailboxes._google_flow", lambda **kw: fake)
    monkeypatch.setattr("cockpit.api.mailboxes._discover_email", lambda creds: lab.sender.email_address)
    r = lab.c.get(path+"callback", params={"code": "sample", "state": flow.json()["state"]}, follow_redirects=False)
    assert "connected=1" in r.headers["location"]
    def grant():
        return next(row for row in lab.c.get("/api/mailboxes").json() if row["id"] == lab.sender.id)["grant"]
    first = grant()
    assert first["basis"] == "testing"
    assert (datetime.fromisoformat(first["review_by"]) - datetime.fromisoformat(first["granted_at"])).days == 7
    from engine.adapters.db_token_store import DbTokenStore
    DbTokenStore(store=lab.store, mailbox_id=lab.sender.id).save(creds)
    monkeypatch.setenv("AUTOREACH_GOOGLE_AUDIENCE", "production")
    assert grant() == first
    assert "new-offline" not in lab.c.get("/api/mailboxes").text


@pytest.mark.parametrize("scenario", ["matched", "wrong-thread", "missing-reply", "paused", "off"])
def test_monitor_readback_is_one_worker_pass_over_only_two_known_ids(lab, google, monkeypatch, scenario):
    from engine.storage import reply_monitor
    from engine.worker.celery_app import schedule_reply_polls
    import importlib
    worker = importlib.import_module("engine.worker.celery_app")
    monkeypatch.setenv("AUTOREACH_REPLY_SYNC_ENABLED", "1")
    monkeypatch.setattr(worker, "_build_runtime", lambda: (None, lab.store, None, None))
    path = _send(lab)
    google.set_reply()
    before = lab.c.post(path+"/reply", json={}).json()["check"]
    assert before["replied"]
    seen = []

    def read(**params):
        seen.append(params)
        ids = [{"id": "out"}] if scenario == "missing-reply" else [{"id": "out"}, {"id": "in"}]
        return _Request(lambda: {"id": "different" if scenario == "wrong-thread" else "one-thread", "messages": ids})

    google.threads = lambda: SimpleNamespace(get=read)
    control = "/api/mailboxes/" + lab.sender.id + "/monitor"
    assert not reply_monitor.generation(lab.store, lab.other.id)
    assert schedule_reply_polls.run()["test_thread"] == "idle"
    assert lab.c.post(control, json={"enabled": True}).is_success
    assert lab.c.post(control+"/check", json={"confirmed": True, "thread_id": "arbitrary"}).status_code == 422
    assert lab.c.post(control+"/check", json={"confirmed": True}).status_code == 202
    assert lab.c.post(control+"/check", json={"confirmed": True}).status_code == 409
    if scenario == "paused":
        assert lab.c.post("/api/mailboxes/"+lab.sender.id+"/pause").is_success
    if scenario == "off":
        assert lab.c.post(control, json={"enabled": False}).is_success
    outcome = schedule_reply_polls.run()
    assert outcome["queued"] == 0
    assert schedule_reply_polls.run()["test_thread"] == "idle"
    listing = next(r for r in lab.c.get("/api/mailboxes").json() if r["id"] == lab.sender.id)
    status = listing["monitor"]
    if scenario in ("paused", "off"):
        assert seen == [] and not status["enabled"]
    else:
        assert seen == [dict(userId="me", id="one-thread", format="minimal", fields="id,messages(id)")]
        expected = "matched" if scenario == "matched" else "unverified"
        assert outcome["test_thread"] == status["proof_state"] == expected
        assert not status["last_success"] and status["proof_at"] and "one-thread" not in str(listing)
    assert len(google.sent) == 1 and google.read == ["in"] and not google.inserts
    assert lab.c.get(PATH).json()["check"] == before
    assert lab.store.get_mailbox(lab.other.id).status == "paused"


def test_grant_uses_shorter_provider_expiry_and_never_reuses_another_client(monkeypatch):
    from datetime import timedelta
    from engine.adapters.google_grant import record_consent, grant_summary
    from engine.adapters.gmail_token_store import merge_gmail_token_payload, gmail_credentials_are_sendable
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "one")
    monkeypatch.setenv("AUTOREACH_GOOGLE_AUDIENCE", "testing")
    now = datetime.now(timezone.utc)
    info = {"client_id": "one", "refresh_token": "fixture"}
    record_consent(info, None, {"refresh_token_expires_in": "1800"}, now=now)
    assert grant_summary(info, now=now)["basis"] == "provider"
    assert gmail_credentials_are_sendable(info, now=now)[0]
    assert not gmail_credentials_are_sendable(info, now=now + timedelta(minutes=31))[0]
    assert not merge_gmail_token_payload({"client_id": "new"}, info).get("refresh_token")
    prior = dict(info)
    record_consent(info, prior, {}, now=now + timedelta(days=1))
    assert prior == info
    custom = {"client_id": "another", "refresh_token": "other"}
    record_consent(custom, None, {}, now=now)
    assert grant_summary(custom)["audience"] == "unknown" and not grant_summary(custom)["review_by"]


@pytest.mark.parametrize("flow_type", ["mailboxes", "calendar"])
@pytest.mark.parametrize("exchange", ["new", "missing", "partial", "changed"])
def test_project_move_requires_fresh_complete_matching_consent(lab, monkeypatch, flow_type, exchange):
    from urllib.parse import parse_qs, urlparse
    path = "/api/" + flow_type + "/connect/"
    monkeypatch.setenv("AUTOREACH_GOOGLE_AUDIENCE", "testing")
    monkeypatch.setenv("AUTOREACH_GOOGLE_MAIL_CLIENT_ID", "separate.example.test")
    assert lab.c.post(path+"start", json={"mailbox_id": lab.sender.id}).status_code == 400
    monkeypatch.setenv("AUTOREACH_GOOGLE_MAIL_CLIENT_SECRET", "separate-test-fixture")
    monkeypatch.setenv("AUTOREACH_GOOGLE_MAIL_AUDIENCE", "production")
    old = lab.store.get_mailbox(lab.sender.id)
    def status():
        return next(row["grant"] for row in lab.c.get("/api/mailboxes").json() if row["id"] == lab.sender.id)
    assert status()["switch_available"] and status()["next_audience"] == "production"
    begin = lab.c.post(path+"start", json={"mailbox_id": lab.sender.id})
    assert begin.status_code == 200
    grant = parse_qs(urlparse(begin.json()["authorization_url"]).query)
    assert grant["client_id"] == ["separate.example.test"]
    assert grant["access_type"] == ["offline"]
    assert "separate-test-fixture" not in begin.text
    assert "separate.example.test" not in lab.c.get("/api/auth/social-config").text
    fake = SimpleNamespace(credentials=SimpleNamespace(
        token="test-access", refresh_token=None if exchange == "missing" else "new-consent",
        granted_scopes=GOOGLE_MAILBOX_SCOPES if exchange != "partial" else [GOOGLE_MAILBOX_SCOPES[0]],
        scopes=GOOGLE_MAILBOX_SCOPES, expiry=datetime.now(timezone.utc) + timedelta(hours=1),
    ), fetch_token=lambda **kw: {})
    monkeypatch.setattr("google_auth_oauthlib.flow.Flow.from_client_config", lambda *a, **kw: fake)
    monkeypatch.setattr("cockpit.api." + flow_type + "._discover_email", lambda *a: lab.sender.email_address)
    if exchange == "changed":
        monkeypatch.setenv("AUTOREACH_GOOGLE_MAIL_CLIENT_ID", "future.example.test")
    r = lab.c.get(path+"callback", params={"code": "test", "state": begin.json()["state"]}, follow_redirects=False)
    saved = lab.store.get_mailbox(lab.sender.id)
    assert saved.status == old.status and lab.store.get_mailbox(lab.other.id).status == "paused"
    if exchange == "new":
        assert r.status_code == (303 if flow_type == "mailboxes" else 200)
        assert saved.oauth_client_id == "separate.example.test"
        assert saved.credentials_json["refresh_token"] == "new-consent"
        assert not status()["switch_available"] and status()["audience"] == "production"
        assert status()["review_by"] is None
    else:
        if flow_type == "mailboxes":
            assert "error=" in r.headers["location"]
        else:
            assert r.status_code in (400, 409)
        assert saved.credentials_json == old.credentials_json
        assert saved.oauth_client_id == old.oauth_client_id


@pytest.mark.parametrize("scenario", ["same", "different", "error", "pause", "disconnect"])
def test_refresh_finishing_after_reconsent_cannot_replace_or_revoke_it(lab, monkeypatch, scenario):
    from engine.adapters.db_token_store import DbTokenStore
    from engine.adapters.gmail_token_store import TokenInvalid
    from google.auth.exceptions import RefreshError

    original = lab.sender
    fresh = {"token": "current", "refresh_token": "fresh-consent", "scopes": list(GOOGLE_MAILBOX_SCOPES)}
    def refresh(_):
        if scenario == "pause":
            lab.store.update_mailbox_status(original.id, status="paused")
        elif scenario == "disconnect":
            assert lab.c.delete("/api/mailboxes/" + original.id).status_code == 204
        else:
            assert lab.store.renew_gmail(original, user_id=lab.user, credentials_json=fresh,
                client_id="new-app" if scenario == "different" else original.oauth_client_id, client_secret="fixture")
            if scenario == "error":
                raise RefreshError("old connection can no longer be used")
    stale = SimpleNamespace(token="old", expired=True, refresh_token="test-only", refresh=refresh,
                            client_id=original.oauth_client_id, scopes=GOOGLE_MAILBOX_SCOPES)
    monkeypatch.setattr("engine.adapters.db_token_store.build_google_credentials", lambda *a, **kw: stale)
    tokens = DbTokenStore(store=lab.store, mailbox_id=original.id)
    if scenario == "pause":
        tokens.load()
        assert lab.store.get_mailbox(original.id).status == "paused"
        return
    with pytest.raises(TokenInvalid):
        tokens.load()
    tokens.mark_invalid("stale")
    current = lab.store.get_mailbox(original.id)
    if scenario == "disconnect":
        assert current.status == "revoked" and not current.credentials_json
    else:
        assert current.credentials_json == fresh and current.status == "active" and not current.last_error


def test_gmail_only_consent_is_explicit_and_preserves_calendar_when_renewing(lab, monkeypatch):
    from urllib.parse import parse_qs, urlparse
    from cockpit.api.mailboxes import decode_mailbox_oauth_state
    path = "/api/mailboxes/connect/"
    def begin(gmail_only):
        return lab.c.post(path+"start", json={"mailbox_id": lab.sender.id, "gmail_only": gmail_only})
    assert begin(True).status_code == 409
    assert begin("false").status_code == 422
    assert begin(False).status_code == 200
    gmail = [s for s in GOOGLE_MAILBOX_SCOPES if "calendar" not in s]
    lab.store.save_mailbox(replace(lab.sender, credentials_json={"scopes": gmail, "refresh_token": "previous"}))
    snapshot = next(m for m in lab.c.get("/api/mailboxes").json() if m["id"] == lab.sender.id)
    assert snapshot["calendar_connected"] is False
    data = begin(True).json()
    scopes = parse_qs(urlparse(data["authorization_url"]).query)["scope"][0].split()
    assert set(scopes) == set(gmail)
    assert decode_mailbox_oauth_state(data["state"])["gmail_only"] is True
    requested = []
    def exchange(*args, **kw):
        requested.append(kw["scopes"])
        return SimpleNamespace(credentials=SimpleNamespace(
            token="test-access", refresh_token="new-offline", granted_scopes=gmail, scopes=gmail,
        ), fetch_token=lambda **kw: {})
    monkeypatch.setattr("google_auth_oauthlib.flow.Flow.from_client_config", exchange)
    monkeypatch.setattr("cockpit.api.mailboxes._discover_email", lambda creds: lab.sender.email_address)
    response = lab.c.get(path+"callback", params={"code":"sample","state":data["state"]}, follow_redirects=False)
    assert "connected=1" in response.headers["location"] and requested == [gmail]
    assert lab.store.get_mailbox(lab.sender.id).credentials_json["refresh_token"] == "new-offline"
    assert lab.store.get_mailbox(lab.other.id).status == "paused"
