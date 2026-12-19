"""Operator-visible outcomes. Real FastAPI handlers and SQL storage, no external send."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from cockpit import create_app
from engine.core.types import EventKind


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOREACH_RUNTIME_SMART_DISPATCH", "0")
    app = create_app(db_url=f"sqlite:///{tmp_path / 'pilot.sqlite'}")
    with TestClient(app) as client:
        registered = client.post("/api/auth/signup", json={
            "email": "pilot@example.test", "password": "Workflow1!", "company_name": "Pilot",
        })
        client.headers.update({"Authorization": f"Bearer {registered.json()['access_token']}"})
        yield client


def campaign(client, *, threshold=50):
    r = client.post("/api/campaigns", json={
        "customer_name": "Pilot", "offer": "Trial", "icp_description": "Ops",
        "body_template": "Hi {first_name}, can we discuss our {offer}?",
        "subject_template": "Hello {first_name}", "auto_discover_people": False,
        "hitl_threshold": threshold, "send_gap_seconds": 0, "personalize_enabled": False,
    })
    assert r.status_code == 201, r.text
    return r.json()["id"]


def upload(client, cid, n):
    data = "email,name\n" + "".join(f"qa{i}@example.test,Jesse {i}\n" for i in range(n))
    return client.post("/api/contacts/upload", params={"campaign_id": cid},
                       files={"file": ("leads.csv", data, "text/csv")})


def awaiting(client, cid):
    return client.get(f"/api/campaigns/{cid}").json()["jobs_awaiting_approval"]


def overlap(n, call):
    barrier = Barrier(n)
    def invoke(_):
        barrier.wait(timeout=30)
        return call()
    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(invoke, range(n)))


def events(client, cid, kind):
    return list(client.app.state.events.list_recent(engagement_id=cid, kind=kind.value))


def test_overlapping_ticks_and_approvals_have_one_winner(pilot):
    cid = campaign(pilot)
    upload(pilot, cid, 10)
    path = f"/api/campaigns/{cid}"
    runs = overlap(8, lambda: pilot.post(path + "/tick"))
    assert all(r.status_code == 200 for r in runs)
    assert sum(r.json()["result"]["planned"] for r in runs) == 10
    assert sum(r.json()["result"]["executed"] for r in runs) == 10
    assert len(events(pilot, cid, EventKind.JOB_CREATED)) == 10
    assert len(events(pilot, cid, EventKind.JOB_AWAITING_APPROVAL)) == 10
    job = awaiting(pilot, cid)[0]
    results = overlap(5, lambda: pilot.post(path + "/approve-job/" + job["id"]))
    assert sorted(r.status_code for r in results) == [200, 409, 409, 409, 409]
    result = next(r.json() for r in results if r.status_code == 200)
    assert result["sent"] is False and result["dry_run"] is True
    assert len(events(pilot, cid, EventKind.JOB_APPROVED)) == 1
    assert len(events(pilot, cid, EventKind.JOB_STARTED)) == 1
    assert len(events(pilot, cid, EventKind.EMAIL_DRY_RUN)) == 1
    assert not events(pilot, cid, EventKind.EMAIL_SENT)
    assert pilot.app.state.store.get_prospect(job["prospect_id"]).status == "new"


def test_paused_campaign_cannot_dispatch_a_waiting_draft(pilot):
    cid = campaign(pilot)
    upload(pilot, cid, 1)
    path = f"/api/campaigns/{cid}"
    pilot.post(path + "/tick")
    job = awaiting(pilot, cid)[0]
    assert pilot.post(path + "/pause").status_code == 200
    assert pilot.post(path + "/approve-job/" + job["id"]).status_code == 409
    assert len(awaiting(pilot, cid)) == 1
    assert not events(pilot, cid, EventKind.JOB_STARTED)


def test_manual_approval_does_not_expire_and_rejection_does_not_starve_queue(pilot):
    cid = campaign(pilot, threshold=0)
    upload(pilot, cid, 14)
    path = f"/api/campaigns/{cid}"
    pilot.post(path + "/tick")
    first = awaiting(pilot, cid)
    assert len(first) == 10
    for job in first:
        assert pilot.post(path + "/reject-job/" + job["id"]).is_success
    pilot.post(path + "/tick")
    assert len(awaiting(pilot, cid)) == 4
    assert not events(pilot, cid, EventKind.JOB_STARTED)


def test_csv_replay_and_counts_past_ten_thousand(pilot):
    cid = campaign(pilot)
    assert upload(pilot, cid, 10_001).json()["loaded"] == 10_001
    assert pilot.get(f"/api/campaigns/{cid}").json()["prospect_count"] == 10_001
    replay = upload(pilot, cid, 10_001).json()
    assert (replay["loaded"], replay["skipped_existing"]) == (0, 10_001)


def test_parallel_imports_count_only_net_new_addresses_and_match_status(pilot):
    cid = campaign(pilot)
    results = overlap(3, lambda: upload(pilot, cid, 1000))
    assert sum(r.json()["loaded"] for r in results) == 1000
    assert sum(r.json()["skipped_existing"] for r in results) == 2000
    page = pilot.get("/api/contacts", params={"campaign_id": cid, "status": "booked"})
    assert page.json()["data"] == []
    bad = pilot.post("/api/contacts/upload", params={"campaign_id": cid},
                     files={"file": ("bad.csv", "first_name\nJo\n", "text/csv")})
    assert bad.status_code == 422 and "email" in bad.json()["detail"]


def test_replayed_booking_is_one_outcome_even_for_an_equivalent_timezone(pilot):
    cid = campaign(pilot)
    upload(pilot, cid, 1)
    contact = pilot.get("/api/contacts", params={"campaign_id": cid}).json()["data"][0]
    data = {"campaign_id": cid, "prospect_id": contact["id"],
            "scheduled_for": datetime(2030, 1, 1, 10, 0, tzinfo=timezone.utc).isoformat()}
    meetings = overlap(5, lambda: pilot.post("/api/meetings", json=data))
    data["scheduled_for"] = "2030-01-01T15:30:00+05:30"
    meetings.append(pilot.post("/api/meetings", json=data))
    assert len({r.json()["id"] for r in meetings}) == 1
    assert len(events(pilot, cid, EventKind.MEETING_BOOKED)) == 1
    assert pilot.get("/api/analytics/dashboard").json()["totals"]["total_booked"] == 1


def test_contact_presence_is_not_verification_or_a_phone(pilot, monkeypatch):
    monkeypatch.setenv("AUTOREACH_ENRICHMENT_ENABLED", "1")
    cid = campaign(pilot)
    upload(pilot, cid, 1)
    row = pilot.get("/api/contacts", params={"campaign_id": cid}).json()["data"][0]
    assert row["email_verification"] == "unknown"
    path = f"/api/enrichment/prospect/{row['id']}"
    phone = pilot.post(path + "/phone", json={}).json()
    assert phone["verification_status"] == "unknown"
    assert not phone["persisted"] and phone["phone"] is None and phone["fields"] == {}
    assert "phone" not in pilot.app.state.store.get_prospect(row["id"]).research
    email = pilot.post(path, json={"required_fields": ["email"]}).json()
    assert email["verification_status"] != "verified"
    assert not email["fields"].get("email_2")
    monkeypatch.setenv("AUTOREACH_ENRICHMENT_ENABLED", "0")
    assert pilot.post(path, json={}).status_code == 503
    assert pilot.post(path + "/phone", json={}).status_code == 503


def test_phone_source_does_not_synthesize_extra_numbers(pilot, monkeypatch):
    from engine.services.apollo_spider_engine import PhoneOsintRecord, PhoneOsintResult
    monkeypatch.setenv("AUTOREACH_ENRICHMENT_ENABLED", "1")
    cid = campaign(pilot)
    upload(pilot, cid, 1)
    row = pilot.get("/api/contacts", params={"campaign_id": cid}).json()["data"][0]
    record = PhoneOsintRecord(e164="+12025550123", formatted="+1 202 555 0123", phone_type="switchboard",
                              source="fixture", source_url="https://example.test/contact", confidence=0.51)
    fixture = PhoneOsintResult(domain="example.test", company_name="Test", primary_phone=record.e164,
                               direct_dial="", records=[record], confidence=record.confidence)
    monkeypatch.setattr("engine.services.apollo_spider_engine.extract_osint_phones_for_domain",
                        lambda *a, **kw: fixture)
    result = pilot.post(f"/api/enrichment/prospect/{row['id']}/phone", json={}).json()
    assert result["phone_e164"] == record.e164 and result["persisted"]
    assert result["confidence"] == record.confidence
    assert result["phone_2"] is result["phone_3"] is None
    assert result["fields"]["phone"] == pilot.app.state.store.get_prospect(row["id"]).research["phone"]


def test_paused_campaign_keeps_work_private_until_resume(pilot):
    from engine.core.types import EventKind

    created = pilot.post("/api/campaigns", json={
        "customer_name": "Studio", "offer": "Demo", "icp_description": "Studios",
        "start_paused": True, "auto_discover_people": True, "monthly_budget_cents": 12500,
        "message_mode": "template", "subject_template": "Question for {first_name}",
        "body_template": "Hi {first_name}, are you free for a demo?",
    }).json()
    assert created["status"] == "paused"
    assert not created.get("discovery_kickoff")
    cid = created["id"]
    path = f"/api/campaigns/{cid}"
    assert upload(pilot, cid, 1).is_success
    pilot.post(path + "/tick")
    assert not events(pilot, cid, EventKind.JOB_CREATED)
    assert pilot.post(path + "/resume").is_success
    assert pilot.post(path + "/tick").is_success
    assert awaiting(pilot, cid)[0]["subject"] == "Question for Jesse"
    assert pilot.get(path).json()["monthly_budget_cents"] == 12500


def test_reimported_workspace_optout_survives_archival_and_export(pilot):
    import hashlib
    import json
    from dataclasses import replace

    cid = campaign(pilot)
    upload(pilot, cid, 1)
    store = pilot.app.state.store
    ops = pilot.app.state.ops
    contact = next(iter(store.list_prospects(cid)))
    ops.record_reply(engagement_id=cid, prospect_id=contact.id, classification="do_not_contact",
                     snippet="Private text for the mailbox only.")
    store.save_prospect(replace(contact, status="contacted"))
    assert store.get_prospect(contact.id).status == "unsubscribed"
    assert pilot.delete(f"/api/campaigns/{cid}").is_success
    new_cid = campaign(pilot)
    path = f"/api/campaigns/{new_cid}"
    upload(pilot, new_cid, 1000)
    pilot.post(path + "/tick")
    assert all(job["to_email"] != contact.email for job in awaiting(pilot, new_cid))
    exported = pilot.get(path + "/export")
    assert exported.status_code == 200
    assert "attachment" in exported.headers["content-disposition"]
    assert "no-store" in exported.headers["cache-control"]
    data = exported.json()
    assert data["format"] == "attainly.campaign.v1"
    assert len(data["contacts"]) == 1000
    assert len(data["jobs"]) == 10
    assert [row["email"] for row in data["suppressions"]] == [contact.email]
    assert data["suppressions"][0]["observed_at"]
    assert data["campaign"][0]["id"] == new_cid
    from datetime import datetime, timedelta
    stamp = datetime.fromisoformat(data["campaign"][0]["exported_at"])
    assert stamp.utcoffset() == timedelta(0)
    assert abs((datetime.now(stamp.tzinfo) - stamp).total_seconds()) < 60
    assert "subject" not in exported.text and "body_text" not in exported.text
    assert "Private text" not in pilot.get(f"/api/campaigns/{cid}/export").text
    for key, summary in data["manifest"].items():
        encoded = "".join(json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          + "\n" for row in data[key])
        assert summary == {"rows": len(data[key]), "sha256": hashlib.sha256(encoded.encode()).hexdigest()}


def test_csv_cannot_populate_internal_meeting_state(pilot):
    cid = campaign(pilot)
    csv = "email,gcal_event_id,meeting_booked_at,meet_link,next_send_after,custom\n"
    csv += "qa@example.test,event,2032-01-01,example,2099-01-01,real\n"
    assert pilot.post("/api/contacts/upload", params={"campaign_id": cid},
                      files={"file": ("contacts.csv", csv, "text/csv")}).is_success
    contact = next(iter(pilot.app.state.store.list_prospects(cid)))
    assert contact.raw == {"email": "qa@example.test", "custom": "real"}


@pytest.mark.parametrize("limit", ["campaign", "mailbox", "budget"])
def test_simultaneous_approvals_can_only_reserve_one_slot(pilot, limit):
    from dataclasses import replace
    from uuid import uuid4
    from engine.auth.mailbox_models import Mailbox

    cid = campaign(pilot)
    store = pilot.app.state.store
    tid = store.get_engagement_tenant_id(cid)
    mailbox_id = uuid4().hex
    store.save_mailbox(Mailbox(id=mailbox_id, tenant_id=tid, email_address="sender@example.test",
                               max_emails_per_day=1 if limit == "mailbox" else 100))
    eng = store.get_engagement(cid)
    store.save_engagement(replace(eng, metadata={"max_emails_per_day": 1 if limit == "campaign" else 200},
                                  monthly_budget_cents=1 if limit == "budget" else 100), tenant_id=tid)
    def reserve():
        key = uuid4().hex
        return key, store.reserve_delivery(key, cid, mailbox_id)
    outcomes = overlap(8, reserve)
    winners = [key for key, decision in outcomes if decision.allowed]
    assert len(winners) == 1
    assert store.get_mailbox(mailbox_id).emails_sent_today == 1
    store.finish_delivery(winners[0], outcome="failed")
    assert store.get_mailbox(mailbox_id).emails_sent_today == 0
    key, approved = reserve()
    assert approved.allowed
    store.finish_delivery(key, outcome="unknown")
    assert not reserve()[1].allowed
    assert not store.reserve_delivery(key, cid, mailbox_id).allowed


def test_two_mailboxes_one_reply_one_provider_call_and_one_receipt(pilot, monkeypatch):
    """Real mailbox routing, MIME, FastAPI and SQL. Only the Google boundary is replaced."""
    import base64
    import email
    import email.policy
    from threading import Event
    from uuid import uuid4
    from engine.auth.mailbox_models import Mailbox
    from engine.adapters.db_token_store import DbTokenStore

    store = pilot.app.state.store
    cid = campaign(pilot)
    upload(pilot, cid, 1)
    prospect = next(iter(store.list_prospects(cid)))
    tid = store.get_engagement_tenant_id(cid)
    first, origin = uuid4().hex, uuid4().hex
    for i, key in enumerate((first, origin)):
        store.save_mailbox(Mailbox(id=key, tenant_id=tid, email_address=f"sender{i}@example.test"))
    reply = pilot.app.state.ops.record_reply(
        engagement_id=cid, prospect_id=prospect.id, classification="interested",
        snippet="Can we meet?", external_message_id=uuid4().hex,
    )
    receipt = uuid4().hex
    assert store.claim_receipt(receipt, engagement_id=cid, mailbox_id=origin, thread_id="thread-A",
                               rfc_message_id="<inbound@example.test>", subject="Re: proposal")
    store.finish_receipt(receipt, "reply", reply.id)
    pending, release = Event(), Event()
    calls = []
    class Provider:
        def users(self):
            return self

        def messages(self):
            return self

        def send(self, *, userId, body):
            calls.append(body)
            return self

        def execute(self):
            pending.set()
            assert release.wait(10)
            return {"id": "accepted", "threadId": "thread-A"}

    monkeypatch.setattr(DbTokenStore, "load", lambda self: object())
    monkeypatch.setattr(DbTokenStore, "save", lambda self, value: None)
    monkeypatch.setattr("googleapiclient.discovery.build", lambda *a, **kw: Provider())
    monkeypatch.delenv("AUTOREACH_GMAIL_DRY_RUN", raising=False)
    path = f"/api/inbox/{reply.id}"
    with ThreadPoolExecutor(2) as pool:
        request = pool.submit(pilot.post, path + "/send", json={"body_text": "Yes. How is Thursday?"})
        try:
            assert pending.wait(10)
            assert pilot.post(path + "/send", json={"body_text": "This edit lost."}).status_code == 409
            assert pilot.post(path + "/discard").status_code == 409
        finally:
            release.set()
        assert request.result().json()["sent"] is True
    assert pilot.post(path + "/approve").json()["already_sent"] is True
    assert len(calls) == 1 and calls[0]["threadId"] == "thread-A"
    mime = email.message_from_bytes(base64.urlsafe_b64decode(calls[0]["raw"]), policy=email.policy.default)
    assert mime["From"] == "sender1@example.test"
    assert mime["Subject"] == "Re: proposal"
    assert mime["In-Reply-To"] == mime["References"] == "<inbound@example.test>"
    assert store.get_mailbox(origin).emails_sent_today == 1
    assert store.get_mailbox(first).emails_sent_today == 0
    assert store.get_reply(reply.id).suggested_reply == "Yes. How is Thursday?"
    assert len(events(pilot, cid, EventKind.REPLY_SENT)) == 1
    assert len(events(pilot, cid, EventKind.EMAIL_SENT)) == 1
    assert len(store.pollable_threads(cid, origin, after="", limit=10)) == 1


def test_manual_record_rejects_unrelated_reply_and_naive_time(pilot):
    cid = campaign(pilot)
    upload(pilot, cid, 2)
    p1, p2 = list(pilot.app.state.store.list_prospects(cid))
    reply = pilot.app.state.ops.record_reply(engagement_id=cid, prospect_id=p1.id,
                                              snippet="Thursday works", classification="interested")
    body = {"campaign_id": cid, "prospect_id": p2.id, "reply_id": reply.id,
            "scheduled_for": "2030-01-17T12:30:00Z"}
    assert pilot.post("/api/meetings", json=body).status_code == 422
    body["prospect_id"] = p1.id
    assert pilot.post("/api/meetings", json={**body, "scheduled_for": "2030-01-17T12:30"}).status_code == 422
    assert not events(pilot, cid, EventKind.MEETING_BOOKED)
    assert pilot.post("/api/meetings", json=body).status_code == 201


def test_calcom_reschedule_keeps_one_outcome_and_cancel_stops_followups(pilot, monkeypatch):
    import hashlib
    import hmac
    import json
    import secrets

    cid = campaign(pilot)
    upload(pilot, cid, 1)
    store = pilot.app.state.store
    prospect = next(iter(store.list_prospects(cid)))
    signing = secrets.token_hex(32)
    monkeypatch.setenv("CALCOM_WEBHOOK_SECRET", signing)

    def notify(trigger, date, uid="booking-110"):
        payload = {"triggerEvent": trigger, "payload": {
            "attendees": [{"email": prospect.email}], "uid": uid,
            "startTime": date + "T12:30:00Z", "metadata": {"campaign_id": cid},
        }}
        body = json.dumps(payload).encode()
        signature = hmac.new(signing.encode(), body, hashlib.sha256).hexdigest()
        return pilot.post("/webhooks/calcom/booking", content=body,
                          headers={"Content-Type": "application/json", "X-Cal-Signature-256": signature}).json()

    original = notify("BOOKING_CREATED", "2030-01-17")["booked"][0]
    assert not notify("BOOKING_RESCHEDULED", "2030-01-18", "booking-11")["matched"]
    for _ in range(2):
        assert notify("BOOKING_RESCHEDULED", "2030-01-19")["booked"][0] == original
    meeting, = list(store.list_meetings(cid))
    assert meeting.scheduled_for.day == 19 and meeting.status == "booked"
    assert len(events(pilot, cid, EventKind.MEETING_RESCHEDULED)) == 1
    for _ in range(2):
        assert notify("BOOKING_CANCELLED", "2030-01-19")["matched"]
    assert len(events(pilot, cid, EventKind.MEETING_CANCELLED)) == 1
    assert store.get_prospect(prospect.id).status == "replied"
    assert store.get_meeting(meeting.id).status == "cancelled"


def test_one_contact_replay_reuses_csv_policy_and_links_account(pilot):
    cid = campaign(pilot)
    data = {"email": " Shopper@Example.Test ", "company": "Example", "campaign_id": cid}
    results = overlap(4, lambda: pilot.post("/api/contacts", json=data))
    assert sorted(r.status_code for r in results) == [201, 409, 409, 409]
    store = pilot.app.state.store
    contact, = store.list_prospects(cid)
    assert contact.email == "shopper@example.test"
    assert store.get_account(contact.research["account_id"]).company_domain == "example.test"
    store.suppress_address(cid, contact.email)
    next_id = campaign(pilot)
    other = pilot.post("/api/contacts", json={**data, "campaign_id": next_id})
    assert other.status_code == 201 and other.json()["status"] == "unsubscribed"
    assert pilot.post("/api/contacts", json={**data, "email": "invalid"}).status_code == 422


def test_archive_cannot_be_reactivated_or_lost_to_a_stale_save(pilot):
    cid = campaign(pilot)
    path = f"/api/campaigns/{cid}"
    store = pilot.app.state.store
    old = store.get_engagement(cid)
    assert pilot.delete(path).status_code == 204
    for action in ("pause", "resume"):
        assert pilot.post(path + "/" + action).status_code in (400, 409)
    assert pilot.patch(path, json={"status": "active"}).status_code == 409
    assert pilot.post(f"/api/operations/campaigns/{cid}/activate").status_code == 409
    store.save_engagement(old, tenant_id=store.get_engagement_tenant_id(cid))
    assert store.get_engagement(cid).status == "cancelled"


def test_interrupted_job_is_held_once_and_never_replayed(pilot):
    from engine.storage.sqlite import jobs_table
    cid = campaign(pilot)
    upload(pilot, cid, 1)
    path = f"/api/campaigns/{cid}"
    pilot.post(path + "/tick")
    draft = awaiting(pilot, cid)[0]
    store = pilot.app.state.store
    job = store.get_job(draft["id"])
    job.state = "running"
    store.save_job(job)
    assert store.reserve_delivery(job.id, cid, None).allowed
    pilot.post(path + "/tick")
    assert store.get_job(job.id).state == "running"
    with store._holder.conn() as c:
        c.execute(jobs_table.update().where(jobs_table.c.id == job.id).values(
            updated_at=datetime.now(timezone.utc) - timedelta(minutes=16),
        ))
    overlap(4, lambda: pilot.post(path + "/tick"))
    unknown, = pilot.get(path).json()["delivery_unknown"]
    assert unknown["id"] == job.id
    assert store.get_job(job.id).state == "delivery_unknown"
    assert len(events(pilot, cid, EventKind.DELIVERY_UNKNOWN)) == 1
    assert not store.reserve_delivery(job.id, cid, None).allowed
    assert pilot.post(path + "/approve-job/" + job.id).status_code == 409
    assert not events(pilot, cid, EventKind.EMAIL_SENT)
    assert not events(pilot, cid, EventKind.EMAIL_DRY_RUN)


def test_microdollar_rollover_holds_and_invalid_historical_metadata(pilot):
    from dataclasses import replace
    from engine.core.types import CostEntry
    cid = campaign(pilot)
    store, ledger = pilot.app.state.store, pilot.app.state.ledger
    store.save_engagement(replace(store.get_engagement(cid), monthly_budget_cents=2),
                          tenant_id=store.get_engagement_tenant_id(cid))
    now = datetime.now(timezone.utc)
    prior = now.replace(day=1) - timedelta(days=1)
    ledger.debit(CostEntry(id=uuid4().hex, engagement_id=cid, job_id=None, category="llm",
                           metadata={"cost_micro_usd": "missing"}, amount_cents=3, occurred_at=prior))
    for _ in range(10):
        ledger.debit(CostEntry(id=uuid4().hex, engagement_id=cid, job_id=None, category="llm",
                               metadata={"cost_micro_usd": 550}, amount_cents=1))
    assert ledger.total_micro_usd(cid) == 35_500
    assert ledger.total_spent_cents(cid) == 4
    assert ledger.cost_by_category(cid) == {"llm": 4}
    assert ledger.monthly_spent_cents(cid) == ledger.remaining_budget_cents(cid) == 1
    def hold():
        key = uuid4().hex
        return key if ledger.hold_cost(cid, key) else None
    key, = [r for r in overlap(6, hold) if r]
    assert not store.reserve_delivery(uuid4().hex, cid, None).allowed
    ledger.release_cost(key)
    assert ledger.hold_cost(cid, key)
    ledger.debit(CostEntry(id=key, engagement_id=cid, job_id=None, category="llm",
                           metadata={"cost_micro_usd": 4500}, amount_cents=1))
    assert ledger.remaining_budget_cents(cid) == 1
    assert not ledger.hold_cost(cid, key)
    assert store.reserve_delivery(uuid4().hex, cid, None).allowed
    assert ledger.remaining_budget_cents(cid) == 0


def test_provider_estimate_has_job_reference_and_capacity_is_checked_first(pilot):
    from dataclasses import replace
    from engine.enrichment.models import EnrichmentCapabilities, EnrichmentProviderResult, EnrichmentRequest
    from engine.enrichment.waterfall import EnrichmentWaterfall
    cid = campaign(pilot)
    store, ledger = pilot.app.state.store, pilot.app.state.ledger
    tid = store.get_engagement_tenant_id(cid)
    store.save_engagement(replace(store.get_engagement(cid), monthly_budget_cents=1), tenant_id=tid)
    calls = []

    class PriceFixture:
        provider_id = "fixture"

        def capabilities(self):
            return EnrichmentCapabilities("fixture", "Fixture", True, True, False, True, 6000)

        def enrich(self, request):
            calls.append(request.email)
            return EnrichmentProviderResult("fixture", True, fields={"company": "Lab"}, confidence=0.7,
                                            cost_micro_usd=6000)

    provider = EnrichmentWaterfall(providers=[PriceFixture()])
    req = EnrichmentRequest(tenant_id=tid, prospect_id=None, email="recipient@example.test")
    first = provider.enrich(req, ledger=ledger, engagement_id=cid)
    second = provider.enrich(req, ledger=ledger, engagement_id=cid)
    assert first.total_cost_micro_usd == 6000 and not second.providers_attempted and len(calls) == 1
    entry, = ledger.list_recent(cid)
    assert entry.job_id == first.job_id and ledger.total_micro_usd(cid) == 6000


def test_daily_maintenance_never_rewrites_a_counter_or_a_smaller_cap(pilot):
    from engine.auth.mailbox_models import Mailbox
    from engine.services.mailbox_health import MailboxHealthMonitor, effective_daily_cap
    store = pilot.app.state.store
    cid = campaign(pilot)
    tid = store.get_engagement_tenant_id(cid)
    mid = uuid4().hex
    store.save_mailbox(Mailbox(id=mid, tenant_id=tid, email_address="mail@example.test",
                               status="warming", max_emails_per_day=2, emails_sent_today=1,
                               last_send_reset=datetime.now(timezone.utc),
                               created_at=datetime.now(timezone.utc) - timedelta(hours=25)))
    monitor = MailboxHealthMonitor(store=store)
    assert sum(overlap(5, lambda: monitor.warmup_tick(tid))) == 1
    mailbox = store.get_mailbox(mid)
    assert mailbox.warmup_day == 1 and effective_daily_cap(mailbox) == 2
    assert mailbox.emails_sent_today == 1
    assert store.reserve_delivery(uuid4().hex, cid, mid).allowed
    assert not store.reserve_delivery(uuid4().hex, cid, mid).allowed


def test_discarded_reply_cannot_be_sent(pilot):
    cid = campaign(pilot)
    upload(pilot, cid, 1)
    p, = pilot.app.state.store.list_prospects(cid)
    reply = pilot.app.state.ops.record_reply(
        engagement_id=cid, prospect_id=p.id, snippet="Details?", suggested_reply="Yes", classification="interested",
    )
    path = f"/api/inbox/{reply.id}"
    assert pilot.post(path + "/discard").is_success
    assert pilot.post(path + "/approve").status_code == 409
    assert not events(pilot, cid, EventKind.REPLY_SENT)


@pytest.mark.parametrize("provider_result", [None, {}, "timeout"])
def test_reply_without_provider_receipt_holds_delivery(pilot, monkeypatch, provider_result):
    from engine.auth.mailbox_models import Mailbox
    from engine.adapters.db_token_store import DbTokenStore
    cid = campaign(pilot)
    upload(pilot, cid, 1)
    store = pilot.app.state.store
    p, = store.list_prospects(cid)
    mailbox = uuid4().hex
    store.save_mailbox(Mailbox(id=mailbox, tenant_id=store.get_engagement_tenant_id(cid),
                               email_address="origin@example.test"))
    reply = pilot.app.state.ops.record_reply(
        engagement_id=cid, prospect_id=p.id, snippet="Demo?", suggested_reply="Thursday?", classification="interested",
    )
    calls = []
    class Provider:
        def users(self):
            return self

        def messages(self):
            return self

        def send(self, **kw):
            calls.append(kw)
            return self

        def execute(self):
            if provider_result == "timeout":
                raise TimeoutError("No provider response")
            return provider_result

    monkeypatch.setattr(DbTokenStore, "load", lambda self: object())
    monkeypatch.setattr(DbTokenStore, "save", lambda self, value: None)
    monkeypatch.setattr("googleapiclient.discovery.build", lambda *a, **kw: Provider())
    monkeypatch.delenv("AUTOREACH_GMAIL_DRY_RUN", raising=False)
    path = f"/api/inbox/{reply.id}"
    for _ in range(2):
        response = pilot.post(path + "/approve")
        assert response.status_code == 409 and "unknown" in response.json()["detail"].lower()
    assert len(calls) == 1
    assert store.get_job("reply_send_" + reply.id).state == "delivery_unknown"
    assert pilot.post(path + "/discard").status_code == 409
    assert len(events(pilot, cid, EventKind.DELIVERY_UNKNOWN)) == 1
    assert not events(pilot, cid, EventKind.REPLY_SENT)
    assert len(pilot.get(f"/api/campaigns/{cid}").json()["delivery_unknown"]) == 1


def test_scheduled_reply_claims_rotate_only_among_active_campaigns(pilot):
    from engine.auth.mailbox_models import Mailbox
    from engine.core.types import Event
    from engine.storage.sqlite import reply_poll_schedule

    store = pilot.app.state.store
    ids = sorted([campaign(pilot), campaign(pilot), campaign(pilot)])
    tid = store.get_engagement_tenant_id(ids[0])
    mid = uuid4().hex
    from engine.adapters.google_scopes import GOOGLE_MAILBOX_SCOPES
    owner = pilot.get("/api/auth/me").json()["user_id"]
    store.save_mailbox(Mailbox(id=mid, tenant_id=tid, user_id=owner, email_address="owner@example.test",
                                credentials_json={"refresh_token": "fixture", "scopes": GOOGLE_MAILBOX_SCOPES}))
    for cid in ids:
        upload(pilot, cid, 1)
        prospect, = store.list_prospects(cid)
        pilot.app.state.events.emit(Event(
            id=uuid4().hex, engagement_id=cid, kind=EventKind.EMAIL_SENT, prospect_id=prospect.id,
            payload={"mailbox_id": mid, "gmail_thread_id": uuid4().hex, "gmail_message_id": uuid4().hex},
        ))
    assert pilot.post(f"/api/campaigns/{ids[0]}/pause").is_success
    assert not [pair for pair in store.claim_reply_polls() if pair[1] == mid]
    store.set_kv("reply_worker_at", datetime.now(timezone.utc).isoformat())
    assert pilot.post(f"/api/mailboxes/{mid}/monitor", json={"enabled": True}).status_code == 200
    claims = overlap(4, lambda: store.claim_reply_polls(limit=5))
    owned = [pair for batch in claims for pair in batch if pair[1] == mid]
    assert owned == [(ids[1], mid)]
    assert not [pair for pair in store.claim_reply_polls() if pair[1] == mid]
    for cid in (ids[2], ids[1]):
        with store._holder.conn() as c:
            c.execute(reply_poll_schedule.update().where(reply_poll_schedule.c.mailbox_id == mid).values(
                next_due=datetime.now(timezone.utc) - timedelta(minutes=1),
            ))
        assert (cid, mid) in store.claim_reply_polls()


def test_self_attestation_covers_only_the_reviewed_addresses(pilot):
    from dataclasses import replace
    from engine.auth.mailbox_models import Mailbox
    from engine.adapters.google_scopes import GMAIL_SEND, GMAIL_READONLY
    cid = campaign(pilot)
    assert upload(pilot, cid, 1).is_success
    store = pilot.app.state.store
    tid = store.get_engagement_tenant_id(cid)
    mid = uuid4().hex
    store.save_mailbox(Mailbox(id=mid, tenant_id=tid, email_address="owner@example.test",
                               credentials_json={"refresh_token": "fixture", "scopes": [GMAIL_SEND, GMAIL_READONLY]}))
    check = {"domain": "example.test", "is_safe_to_send": True}
    store.save_engagement(replace(store.get_engagement(cid), metadata={"deliverability_preflight": check},
                                  monthly_budget_cents=100), tenant_id=tid)
    first, = store.list_prospects(cid)
    path = f"/api/campaigns/{cid}"
    activation = f"/api/operations/campaigns/{cid}/activate"

    def reserve(contact):
        return store.reserve_delivery(uuid4().hex, cid, mid, outbound_to=contact.email, prospect_id=contact.id)

    assert not reserve(first).allowed and not pilot.get(path).json()["audience_confirmed"]
    one = {"permission_confirmed": True, "contact_count": 1,
           "audience_revision": store.audience_revision(cid)}
    assert pilot.post(activation, json=one).is_success
    assert reserve(first).allowed
    assert upload(pilot, cid, 2).json()["loaded"] == 1
    second = next(p for p in store.list_prospects(cid) if p.id != first.id)
    assert not reserve(second).allowed and not store.audience_confirmed(cid)
    assert pilot.post(activation, json=one).status_code == 409
    assert pilot.post(activation, json={**one, "contact_count": 2}).status_code == 409
    assert pilot.post(activation, json={**one, "contact_count": 2,
                                        "audience_revision": store.audience_revision(cid)}).is_success
    assert reserve(second).allowed and store.audience_confirmed(cid)
    data = pilot.get(path + "/export").json()
    assert len({r["confirmation_event_id"] for r in data["contacts"]}) == 2
    assert all(r["operator_confirmed_at"] for r in data["contacts"])
    store.save_prospect(replace(first, email="changed@example.test"))
    assert not reserve(first).allowed
    assert not reserve(store.get_prospect(first.id)).allowed
    assert not store.audience_confirmed(cid)


def test_failed_send_limit_keeps_reviewed_draft_available(pilot, monkeypatch):
    from engine.runtime.results import AdapterResultData
    cid = campaign(pilot)
    upload(pilot, cid, 1)
    path = f"/api/campaigns/{cid}"
    pilot.post(path + "/tick")
    job, = awaiting(pilot, cid)
    source = pilot.app.state.email_adapter
    original = source.execute
    monkeypatch.setattr(source, "execute", lambda *a, **kw: AdapterResultData.fail(
        "Daily allowance reached", policy_blocked=True,
    ))
    blocked = pilot.post(path + "/approve-job/" + job["id"]).json()
    assert not blocked["sent"] and blocked["state"] == "awaiting_approval"
    assert blocked["error"] == "Daily allowance reached"
    assert awaiting(pilot, cid)[0]["body_text"] == job["body_text"]
    monkeypatch.setattr(source, "execute", original)
    assert pilot.post(path + "/approve-job/" + job["id"]).json()["dry_run"]
    assert not events(pilot, cid, EventKind.EMAIL_SENT)


def test_campaign_cursor_indexes_are_added_to_existing_stores(tmp_path):
    """Reopen a pre-index SQLite store and prove neither page needs a secondary sort."""
    from engine import open_storage
    from sqlalchemy import inspect

    url = f"sqlite:///{tmp_path / 'old-cursor.sqlite'}"
    store, *_ = open_storage(url)
    with store._holder.engine.begin() as c:
        c.exec_driver_sql("DROP INDEX IF EXISTS ix_prospects_campaign_cursor")
        c.exec_driver_sql("DROP INDEX IF EXISTS ix_prospects_campaign_status_cursor")
    store._holder.engine.dispose()
    store, *_ = open_storage(url)
    engine = store._holder.engine
    columns = {tuple(i["column_names"]) for i in inspect(engine).get_indexes("prospects")}
    assert {("engagement_id", "id"), ("engagement_id", "status", "id")} <= columns
    with engine.connect() as c:
        for extra in ("", " AND status='new'"):
            plan = c.exec_driver_sql(
                "EXPLAIN QUERY PLAN SELECT * FROM prospects WHERE engagement_id=? AND id>?"
                + extra + " ORDER BY id LIMIT 101", ("campaign-a", "p0500"),
            ).all()
            assert not any("TEMP B-TREE" in row[-1] for row in plan)
            assert any("id>?" in row[-1] for row in plan)
    engine.dispose()


def test_expired_trial_switches_usage_and_import_immediately(pilot):
    from dataclasses import replace
    store = pilot.app.state.store
    cid = campaign(pilot)
    tenant = store.get_tenant(store.get_engagement_tenant_id(cid))
    store.save_tenant(replace(tenant, trial_ends_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
    for path in ("/api/auth/me", "/api/billing/plan", "/api/billing/usage"):
        assert pilot.get(path).json()["plan"] == "free", path
    assert upload(pilot, cid, 501).status_code == 403
    assert pilot.get("/api/billing/usage").json()["usage"]["leads_total"] == 0
    store.save_tenant(replace(tenant, plan="starter", trial_ends_at=None))
    assert pilot.get("/api/billing/usage").json()["plan"] == "starter"
    assert upload(pilot, cid, 501).json()["loaded"] == 501


def test_parallel_campaign_creates_respect_last_available_slot(pilot):
    from dataclasses import replace
    store = pilot.app.state.store
    tid = pilot.get("/api/auth/me").json()["tenant_id"]
    tenant = store.get_tenant(tid)
    store.save_tenant(replace(tenant, plan="free", trial_ends_at=None))
    data = {"customer_name": "Review", "offer": "Notes", "icp_description": "Support",
            "start_paused": True, "auto_discover_people": False}
    attempts = overlap(8, lambda: pilot.post("/api/campaigns", json=data))
    assert sorted(r.status_code for r in attempts) == [201] + [403] * 7
    assert pilot.get("/api/billing/usage").json()["usage"]["campaigns"] == 1
    created = next(r.json()["id"] for r in attempts if r.status_code == 201)
    assert pilot.delete(f"/api/campaigns/{created}").is_success
    assert pilot.post("/api/campaigns", json=data).status_code == 201


def test_sequence_delay_is_a_nonnegative_whole_number_of_days(pilot):
    data = {"customer_name": "Review", "offer": "Notes", "icp_description": "Support",
            "start_paused": True, "auto_discover_people": False}
    for field, invalid in (("delay", "tomorrow"), ("delay", "Day -3"), ("delay", "1.5 days"),
                           ("wait_days", 1.5), ("wait_days", -1), ("wait_days", True),
                           ("delay_days", 9999999999), ("delay", "9" * 4500)):
        sequence = [{"kind": "email"}, {"kind": "email", field: invalid}]
        r = pilot.post("/api/campaigns", json={**data, "sequence": sequence})
        assert r.status_code == 422, (field, r.status_code)
    assert pilot.get("/api/billing/usage").json()["usage"]["campaigns"] == 0
    sequence = [{"kind": "email"}, {"kind": "email", "delay": "Day 3"}, {"kind": "email", "delay": 0}]
    r = pilot.post("/api/campaigns", json={**data, "sequence": sequence})
    assert r.status_code == 201
    assert [s["wait_days"] for s in r.json()["sequence"]] == [0, 3, 0]


def test_inbound_optout_receipt_and_event_are_one_transaction(pilot):
    from engine import Event
    from engine.core.types import Reply
    from sqlalchemy.exc import IntegrityError

    cid = campaign(pilot)
    assert upload(pilot, cid, 1).is_success
    store = pilot.app.state.store
    person, = store.list_prospects(cid)
    receipt, event_id = uuid4().hex, uuid4().hex
    assert store.claim_receipt(receipt, engagement_id=cid, mailbox_id="a", thread_id="t",
                               rfc_message_id="<notice@example.test>", subject="Re: News")
    reply = Reply(id=uuid4().hex, engagement_id=cid, prospect_id=person.id, job_id=None,
                  snippet="Please stop.", classification="do_not_contact", external_message_id="msg")
    event = Event(id=event_id, kind=EventKind.EMAIL_REPLY_RECEIVED, engagement_id=cid, prospect_id=person.id)
    pilot.app.state.events.emit(event)
    with pytest.raises(IntegrityError):
        store.commit_inbound_reply(reply, event, receipt)
    assert not store.reply_origin(reply.id) and not store.get_reply(reply.id)
    assert not store.address_suppressed(cid, person.email)
    assert store.get_prospect(person.id).status == "new"
    pilot.app.state.ops.record_reply(engagement_id=cid, prospect_id=person.id, snippet=reply.snippet,
                                     classification=reply.classification, receipt_id=receipt,
                                     external_message_id=reply.external_message_id)
    saved, = store.list_replies(cid)
    assert store.reply_origin(saved.id)["mailbox_id"] == "a"
    assert store.address_suppressed(cid, person.email)
    assert store.get_prospect(person.id).status == "unsubscribed"


@pytest.mark.parametrize("denied",[False, True])
def test_background_reuses_refresh_and_stops_retrying_a_declined_grant(pilot, monkeypatch, denied):
    from engine.adapters.google_scopes import GOOGLE_MAILBOX_SCOPES
    from engine.auth.mailbox_models import Mailbox
    from engine.services.reply_detector import TenantMailboxReplyDetector
    from engine.storage import reply_monitor
    from engine.services.operations import OperationsService
    from google.auth.exceptions import RefreshError
    from google.oauth2.credentials import Credentials

    store, events = pilot.app.state.store, pilot.app.state.events
    cid = campaign(pilot)
    tid, mid = store.get_engagement_tenant_id(cid), uuid4().hex
    owner = pilot.get("/api/auth/me").json()["user_id"]
    now = datetime.now(timezone.utc)
    grant = {"review_by": (now + timedelta(days=3)).isoformat(), "basis":"testing", "audience":"testing"}
    store.save_mailbox(Mailbox(id=mid, tenant_id=tid, user_id=owner, email_address="owner@example.test",
        oauth_client_id="abc", credentials_json={"token": "stale", "refresh_token":"fixture",
            "client_id":"abc", "expiry": (now-timedelta(hours=1)).isoformat(),
            "offline_grant":grant, "scopes":GOOGLE_MAILBOX_SCOPES}))
    store.set_kv("reply_worker_at", now.isoformat())
    assert pilot.post(f"/api/mailboxes/{mid}/monitor",json={"enabled":True}).status_code == 200
    version = reply_monitor.generation(store,mid)
    refreshed = []
    def refresh(self, request):
        refreshed.append(1)
        if denied:
            raise RefreshError("response", {"error":"invalid_grant"})
        self.token = "cached"
        self.expiry = (now + timedelta(minutes=45)).replace(tzinfo=None)
    monkeypatch.setattr(Credentials, "refresh", refresh)
    detector = TenantMailboxReplyDetector(store=store, events=events, ledger=None,
        ops=OperationsService(store=store,events=events), gmail_build_factory=lambda mailbox: lambda creds: object())
    for _ in range(2):
        result = detector.poll(cid, mailbox_id=mid, monitor_version=version)
        assert result.token_invalid is denied
        assert result.threads_read == 0
    assert len(refreshed) == 1
    saved = store.get_mailbox(mid)
    assert saved.status == "active" and saved.credentials_json["offline_grant"]["review_by"] == grant["review_by"]
    view = next(r for r in pilot.get("/api/mailboxes").json() if r["id"] == mid)
    assert view["ready_for_campaign"] is not denied
    if denied:
        assert view["grant"]["state"] == "reconnect"
        assert store.renew_gmail(saved, user_id=owner, client_id="abc", client_secret="test-only",
            credentials_json={"refresh_token": "renewed", "scopes": GOOGLE_MAILBOX_SCOPES})
        assert version != reply_monitor.generation(store,mid)
        assert next(r for r in pilot.get("/api/mailboxes").json() if r["id"] == mid)["ready_for_campaign"]
    else:
        assert saved.credentials_json["token"] == "cached"


def test_worker_heartbeat_uses_only_data_queries_after_startup(pilot):
    from sqlalchemy import event
    from engine.storage import reply_monitor

    store = pilot.app.state.store
    sql = []
    def track(db, cursor, statement, *rest):
        sql.append(statement.lstrip().split()[0].upper())
    event.listen(store._holder.engine, "before_cursor_execute", track)
    try:
        store.set_kv(reply_monitor.HEARTBEAT, reply_monitor.now().isoformat())
        assert reply_monitor.heartbeat(store)
        store.set_kv(reply_monitor.HEARTBEAT, reply_monitor.now().isoformat())
        assert reply_monitor.heartbeat(store)
    finally:
        event.remove(store._holder.engine, "before_cursor_execute", track)
    assert sql == ["INSERT", "SELECT", "INSERT", "SELECT"]


def test_monitor_matches_the_background_candidates_and_ignores_partial_receipts(pilot):
    from engine.adapters.google_scopes import GOOGLE_MAILBOX_SCOPES
    from engine.auth.mailbox_models import Mailbox
    from engine.core.types import Event
    from dataclasses import replace

    store, sink = pilot.app.state.store, pilot.app.state.events
    cid, mid = campaign(pilot), uuid4().hex
    owner = pilot.get("/api/auth/me").json()["user_id"]
    tenant = store.get_engagement_tenant_id(cid)
    store.save_mailbox(Mailbox(id=mid, tenant_id=tenant, user_id=owner, email_address="main@example.test",
        credentials_json={"refresh_token":"fixture", "scopes":GOOGLE_MAILBOX_SCOPES}))
    assert upload(pilot,cid,3).is_success
    left, held, eligible = store.list_prospects(cid)
    store.save_prospect(replace(held,status="delivery_review"))
    store.set_kv("reply_worker_at", datetime.now(timezone.utc).isoformat())
    assert pilot.post(f"/api/mailboxes/{mid}/monitor",json={"enabled":True}).is_success
    def observe(person, thread, message):
        sink.emit(Event(id=uuid4().hex, engagement_id=cid, kind=EventKind.EMAIL_SENT, prospect_id=person.id,
            payload={"mailbox_id":mid,"gmail_thread_id":thread,"gmail_message_id":message}))
    def count():
        return next(m["monitor"]["threads"] for m in pilot.get("/api/mailboxes").json() if m["id"] == mid)
    observe(left, "partial", "")
    observe(held, "held", "receipt")
    assert count() == 0
    assert not [pair for pair in store.claim_reply_polls() if pair[1] == mid]
    observe(eligible, "one", "sent")
    observe(eligible, "one", "sent2")
    assert count() == 1
    assert (cid, mid) in store.claim_reply_polls()
    auto = store.pollable_threads(cid,mid,after="",limit=10,monitored=True)
    assert [(person.id, thread) for person,thread in auto] == [(eligible.id,"one")]
    assert len(store.pollable_threads(cid,mid,after="",limit=10)) == 3
