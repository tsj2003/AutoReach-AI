"""Real handlers, storage, planning and review. No external sends or paid providers."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from cockpit import create_app
from cockpit.api.market import _index
from cockpit.services.hiring import HiringFeed, HiringUnavailable
from engine.core.types import EventKind

API = "/api/market/campaigns"
LISTING = "https://himalayas.app/companies/company/jobs/revenue-operations"


def join(client):
    signup = client.post("/api/auth/signup", json={
        "email": f"market-{uuid4().hex}@example.test", "password": "LabWorkflow1!", "company_name": "Lab",
    })
    assert signup.status_code in (200, 201)
    client.headers.update({"Authorization": "Bearer " + signup.json()["access_token"]})


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOREACH_RUNTIME_SMART_DISPATCH", "0")
    app = create_app(db_url=f"sqlite:///{tmp_path / 'market.sqlite'}")
    with TestClient(app) as client:
        join(client)
        yield client


def brief():
    return {
        "request_id": str(uuid4()), "name": "Field test", "audience": "Internal notes", "budget_cents": 12550,
        "offer": "We can help with workshop plans.", "subject": "Notes for {company}",
        "message": "Hi {first_name},\n\n{icp_fact}\n\n{offer}",
        "permission_source": "Workshop request",
        "accounts": [
            {"name": "Company", "key": "company", "segment": "Operations", "source": "hiring", "listing": LISTING,
             "opening": "You asked about the workshop.", "contact": {"name": "Ana Hart", "email": "ana@example.test"}},
            {"name": "Second", "key": "second", "segment": "Software", "source": "csv"},
        ],
    }


def save(client, body):
    saved = client.post(API, json=body)
    assert saved.status_code == 201, saved.text
    assert saved.json()["status"] == "paused"
    return "/api/campaigns/" + saved.json()["id"]


def contact(email="other@example.test"):
    return dict(key="csv:second", permission_source="Asked for details", contact={"email": email})


def test_market_paused_replay_and_grounded_draft(lab):
    body = brief()
    path = save(lab, body)
    report = lab.get(path).json()
    assert report["status"] == "paused" and report["execution_mode"] == "Human approval"
    assert report["prospect_count"] == 1 and not report["audience_confirmed"]
    assert len(report["agents"]) == 1 and not report["agents"][0]["config"]["personalize"]
    assert report["monthly_budget_cents"] == 12550
    assert report["market"]["segments"][0]["contacts"] == 1
    assert report["market"]["accounts"][1]["contacts"] == 0
    assert report["market"]["accounts"][0]["url"] == LISTING
    assert "Workshop request" not in str(report)
    lab.post(path + "/tick")
    assert not lab.get(path).json()["jobs_awaiting_approval"]
    again = lab.post(API, json=body)
    assert again.status_code == 200 and again.json()["replayed"]
    assert lab.post(API, json={**body, "offer": "Changed."}).status_code == 409
    link = API + "/" + report["id"] + "/contacts"
    assert lab.post(link, json=contact()).status_code == 201
    assert lab.post(link, json=contact()).status_code == 409
    assert lab.post(path + "/resume").is_success  # local console only
    assert lab.post(link, json=contact("third@example.test")).status_code == 409
    tick = lab.post(path + "/tick")
    assert tick.is_success and tick.json()["result"]["planned"] == 2
    drafts = lab.get(path).json()["jobs_awaiting_approval"]
    # A 60s gap staggers promotion to review. Inspect the scheduled draft too.
    pending = list(lab.app.state.store.list_jobs_by_state("pending", engagement_id=report["id"]))
    assert len(drafts) == len(pending) == 1 and pending[0].requires_approval
    names = {j["company"]: j["body_text"] for j in drafts}
    names[pending[0].payload["company"]] = pending[0].payload["body_text"]
    assert names["Company"] == "Hi Ana,\n\nYou asked about the workshop.\n\nWe can help with workshop plans."
    assert "Internal notes" not in names["Second"] and "{" not in names["Second"]
    assert not list(lab.app.state.events.list_recent(engagement_id=report["id"], kind=EventKind.EMAIL_SENT.value))


def test_concurrent_submissions_make_one_campaign(lab):
    body, gate = brief(), Barrier(5)

    def submit(_):
        gate.wait(timeout=20)
        return lab.post(API, json=body)

    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(submit, range(5)))
    assert sorted(r.status_code for r in results) == [200] * 4 + [201]
    assert len({r.json()["id"] for r in results}) == 1
    assert len(lab.get("/api/campaigns").json()) == 1
    details = lab.get("/api/campaigns/" + results[0].json()["id"]).json()
    assert len(details["agents"]) == 1 and details["prospect_count"] == 1


def test_cordis_source_is_verified_on_save(lab):
    data, pairs = _index()
    firm, project = sorted(pairs)[0]
    body = brief()
    account = {"source": "cordis", "name": data["companies"][firm][0], "key": firm,
               "project": project, "segment": data["projects"][project][-1][0]}
    body["accounts"] = [account]
    path = save(lab, body)
    info = lab.get(path).json()
    assert info["prospect_count"] == 0
    assert info["market"]["accounts"][0]["url"] == "https://cordis.europa.eu/project/id/" + project
    assert data["projects"][project][2] in info["market"]["accounts"][0]["evidence"]
    account["name"] = "Different"
    assert lab.post(API, json=body).status_code == 409


def test_stored_tech_profile_and_contact_keep_the_source_and_segment(lab):
    from cockpit.api.market import _technology
    companies = _technology()["companies"]
    key = sorted(companies)[0]
    name, _, _, industries, types = companies[key]
    body = brief()
    account = dict(key=key, name=name, segment=(industries or types)[0], source="technology",
                   contact={"email": "marketlink@example.test"})
    body["accounts"] = [account]
    path = save(lab, body)
    record = lab.get(path).json()
    assert record["market"]["accounts"][0]["url"] == "https://www.wikidata.org/wiki/" + key
    contact_info = lab.get("/api/contacts", params={"campaign_id": record["id"]}).json()["data"][0]
    assert contact_info["market_segment"] == account["segment"]
    assert contact_info["permission_source"] == body["permission_source"]
    account["segment"] = "missing sector"
    assert lab.post(API, json=body).status_code == 409


def test_missing_permission_duplicate_email_and_invalid_settings(lab):
    body = brief()
    for patch in ({"permission_source": None}, {"budget_cents": 0}, {"subject": "bad\nsubject"},
                  {"message": "{not_a_field}"}, {"status": "active"}, {"accounts": []}):
        assert lab.post(API, json={**body, **patch}).status_code == 422
    body["accounts"][1]["contact"] = {"email": "ANA@example.test"}
    assert lab.post(API, json=body).status_code == 422
    assert lab.get("/api/campaigns").json() == []


def test_limits_rollback_and_workspace_stops(lab):
    store = lab.app.state.store
    first = save(lab, brief())
    cid = first.split("/")[-1]
    tid = store.get_engagement_tenant_id(cid)
    store.suppress_address(cid, "ana@example.test")
    tenant = store.get_tenant(tid)
    store.save_tenant(replace(tenant, plan="free", trial_ends_at=None))
    assert lab.post(API, json=brief()).status_code == 403
    assert len(lab.get("/api/campaigns").json()) == 1
    data = "email\n" + "".join(f"bulk{i}@example.test\n" for i in range(499))
    assert lab.post("/api/contacts/upload", params={"campaign_id": cid},
                    files={"file": ("leads.csv", data)}).json()["loaded"] == 499
    assert lab.delete(first).is_success
    before = brief()
    assert lab.post(API, json=before).status_code == 403
    assert not lab.get("/api/campaigns").json()  # no partially saved campaign or consumed replay key
    store.save_tenant(replace(tenant, plan="starter", trial_ends_at=None))
    new = save(lab, before)
    report = lab.get(new).json()
    assert report["market"]["segments"][0]["opt_outs"] == 1
    assert store.get_prospect(next(iter(store.list_prospects(report["id"]))).id).status == "unsubscribed"
    assert lab.post(new + "/resume").is_success
    lab.post(new + "/tick")
    assert not lab.get(new).json()["jobs_awaiting_approval"]


def test_only_explicit_links_count_and_outcomes_are_distinct(lab):
    path = save(lab, brief())
    ops, store = lab.app.state.ops, lab.app.state.store
    cid = path.split("/")[-1]
    person = next(iter(store.list_prospects(cid)))
    other = ops.add_prospect(engagement_id=cid, email="notlinked@example.test", company="Company")
    for p, label in [(other, "interested"), (person, "auto"), (person, "out_of_office")]:
        ops.record_reply(engagement_id=cid, prospect_id=p.id, classification=label, snippet="Fixture.")
    summary = lambda: lab.get(path).json()["market"]["segments"][0]
    assert summary()["replies"] == 0 and summary()["contacts"] == 1
    for label in ["objection", "interested", "interested"]:
        reply = ops.record_reply(engagement_id=cid, prospect_id=person.id, classification=label, snippet="Fixture.")
    row = summary()
    assert row["accepted"] == 0 and row["replies"] == 1 and row["interested"] == 1 and row["meetings"] == 0
    meeting = ops.book_meeting(engagement_id=cid, prospect_id=person.id, reply_id=reply.id,
                               scheduled_for=datetime.now(timezone.utc))
    assert summary()["meetings"] == 1
    ops.update_meeting_status(meeting.id, status="cancelled")
    assert summary()["meetings"] == 0


def test_campaign_is_bound_to_the_workspace(lab):
    body = brief()
    first = save(lab, body)
    join(lab)
    assert lab.get(first).status_code == 404
    assert lab.post(API + "/" + first.split("/")[-1] + "/contacts", json=contact()).status_code == 404
    assert save(lab, body) != first


def job(**extra):
    return {**dict(guid=LISTING, companyName="Company", companySlug="company",
                   title="Revenue operations", pubDate=90, expiryDate=25000,
                   description="not-for-output", categories=["Sales"], locationRestrictions=["France"]), **extra}


def test_hiring_cache_expires_and_never_exposes_raw_job():
    clock, queries = [100], []

    def fetch(role, page):
        queries.append((role, page))
        if len(queries) > 1:
            raise HiringUnavailable(120)
        return [job(), job(), job(guid="https://example.test"), job(companySlug="wrong")]

    cache = HiringFeed(fetch, lambda: clock[0])
    page = cache.page("Sales", 1)
    assert len(page["items"]) == 1 and "not-for-output" not in str(page) and not page["stale"]
    assert cache.page("Sales", 1) == page and len(queries) == 1
    clock[0] += 3601
    assert cache.page("Sales", 1)["stale"]
    with pytest.raises(HiringUnavailable):
        cache.page("Sales", 2)
    assert len(queries) == 2
    clock[0] += 22000
    with pytest.raises(HiringUnavailable):
        cache.page("Sales", 1)


def test_hiring_closed_roles_are_removed_from_the_cached_page():
    clock = [100]
    cache = HiringFeed(lambda *_: [job(expiryDate=120)], lambda: clock[0])
    assert cache.page("Sales", 1)["items"]
    clock[0] = 120
    assert not cache.page("Sales", 1)["items"]


def test_public_hiring_is_bounded_and_errors_are_visible(lab, monkeypatch):
    from cockpit.api import market

    cache = HiringFeed(lambda *_: [job()], lambda: 100)
    monkeypatch.setattr(market, "feed", cache)
    lab.headers.pop("Authorization")
    assert lab.post(API, json=brief()).status_code == 401
    assert lab.get("/api/market/hiring?role=unknown").status_code == 422
    assert lab.get("/api/market/hiring?page=4").status_code == 422
    for role in market.TOPICS[:6]:
        r = lab.get("/api/market/hiring", params={"role": role})
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    r = lab.get("/api/market/hiring", params={"role": market.TOPICS[6]})
    assert r.status_code == 503 and r.headers["retry-after"] == "60"


def sequence():
    return [dict(wait_days=3, subject="Planning at {company}", message="Hi {first_name}, will a sample help?"),
            dict(wait_days=5, subject="Finishing up", message="Thanks for your time, {first_name}.")]


def test_market_sequence_wait_approval_and_reply_stop(lab):
    from datetime import timedelta
    from engine.core.types import Event
    body = {**brief(), "followups": sequence()}
    path = save(lab, body)
    report = lab.get(path).json()
    assert [step["wait_days"] for step in report["sequence"]] == [0, 3, 5]
    assert report["agents"][0]["config"]["sequence"] == report["sequence"]
    assert lab.post(API, json={**body, "followups": sequence()[:1]}).status_code == 409
    cid = report["id"]
    assert lab.post(path + "/resume").is_success
    store = lab.app.state.store
    person, = store.list_prospects(cid)
    store.save_prospect(replace(person, status="contacted"), tenant_id=store.get_engagement_tenant_id(cid))
    lab.app.state.events.emit(Event(id=uuid4().hex, kind=EventKind.EMAIL_SENT, engagement_id=cid,
        prospect_id=person.id, occurred_at=datetime.now(timezone.utc) - timedelta(days=4),
        payload={"gmail_message_id": "m", "mailbox_id": "b", "gmail_thread_id": "t"}))
    _, early = store.sequence_progress(cid, delays=[3, 5], now=datetime.now(timezone.utc)-timedelta(days=2), limit=5)
    assert not early
    assert lab.post(path + "/tick").json()["result"]["planned"] == 1
    job, = store.list_jobs_by_state("awaiting_approval", engagement_id=cid)
    assert job.requires_approval and job.payload["step"] == 2
    assert job.payload["subject"] == "Planning at Company"
    assert job.payload["body_text"] == "Hi Ana, will a sample help?"
    assert lab.post(path + "/tick").json()["result"]["planned"] == 0
    store.save_prospect(replace(person, status="replied"), tenant_id=store.get_engagement_tenant_id(cid))
    assert not store.sequence_progress(cid, delays=[3, 5], now=datetime.now(timezone.utc)+timedelta(days=20), limit=5)[1]
    denied = lab.post(path + "/approve-job/" + job.id).json()
    assert denied["sent"] is False and "no longer eligible" in denied["error"]
    assert not list(lab.app.state.events.list_recent(engagement_id=cid, kind=EventKind.JOB_STARTED.value))


@pytest.mark.parametrize("patch", [
    {"wait_days": 0}, {"wait_days": True}, {"wait_days": 91}, {"message": "{mystery}"}, {"message": "  "},
    {"subject": "invalid\nsubject"}, {"message": "ok", "auto": True},
])
def test_market_sequence_rejects_unreviewable_steps(lab, patch):
    body = {**brief(), "followups": [{**sequence()[0], **patch}]}
    assert lab.post(API, json=body).status_code == 422
    assert lab.post(API, json={**brief(), "followups": sequence()*2}).status_code == 422
    assert lab.get("/api/campaigns").json() == []


@pytest.mark.parametrize("condition", ["clean", "new-message", "wrong-thread", "missing", "timeout", "paused"])
def test_market_guard_checks_original_sender_and_every_thread_before_provider(lab, monkeypatch, condition):
    from types import SimpleNamespace
    from engine.auth.mailbox_models import Mailbox
    from engine.core.types import Event, Job, JobKind
    from engine.dispatch.adapter import SmartRoutedEmailAdapter
    from engine.storage.sqlite import delivery_reservations
    path = save(lab, {**brief(), "followups": sequence()})
    assert lab.post(path + "/resume").is_success
    cid = path.split("/")[-1]
    store = lab.app.state.store
    tid = store.get_engagement_tenant_id(cid)
    person, = store.list_prospects(cid)
    sender = uuid4().hex
    for mid in (uuid4().hex, sender):
        store.save_mailbox(Mailbox(id=mid, tenant_id=tid, email_address=mid+"@example.test",
            status="paused" if mid == sender and condition == "paused" else "active"))
    for index in (1, 2):
        previous = Job(id=uuid4().hex, engagement_id=cid, agent_id="agent", kind=JobKind.EMAIL_SEND,
                       payload={"step": index}, prospect_id=person.id)
        store.save_job(previous)
        with store._holder.conn() as conn:
            conn.execute(delivery_reservations.insert().values(job_id=previous.id, mailbox_id=sender,
                engagement_id=cid, outcome="accepted", created_at=datetime.now(timezone.utc)))
        lab.app.state.events.emit(Event(id=uuid4().hex, kind=EventKind.EMAIL_SENT, engagement_id=cid,
            job_id=previous.id, prospect_id=person.id,
            payload={"gmail_message_id": f"m{index}", "mailbox_id": sender,
                     "gmail_thread_id": f"t{index}", "to": person.email}))
    sent, checked = [], []

    async def health(mid):
        return SimpleNamespace(status="HEALTHY")

    async def send(**kwargs):
        sent.append(kwargs["mailbox_id"])
        return True

    async def log(*args):
        pass

    def read(*, id, userId, fields, format):
        assert (userId, format, fields) == ("me", "minimal", "id,messages(id)")
        checked.append(id)
        if id == "t1" and condition == "timeout":
            raise TimeoutError
        messages = [{"id": "m"+id[-1]}]
        if id == "t1":
            if condition == "missing":
                messages = []
            if condition == "new-message":
                messages.append({"id": "unprocessed-reply"})
        return SimpleNamespace(execute=lambda: {"id": "other" if condition == "wrong-thread" else id,
                                                "messages": messages})

    def load(tokens):
        assert tokens._read_only and tokens.mailbox_id == sender
        return object()

    monkeypatch.setattr("engine.adapters.db_token_store.DbTokenStore.load", load)
    monkeypatch.setattr("engine.services.mailbox_check._gmail", lambda _, mb:
        SimpleNamespace(users=lambda: SimpleNamespace(threads=lambda: SimpleNamespace(get=read))))
    adapter = SmartRoutedEmailAdapter(store=store, events=None, ledger=None,
        health_monitor=SimpleNamespace(get_health=health, log_sent=log), provider=SimpleNamespace(send_email=send))
    job = Job(id=uuid4().hex, engagement_id=cid, agent_id="agent", kind=JobKind.EMAIL_SEND,
              prospect_id=person.id, payload={"step": 3, "to_email": person.email})
    result = adapter.execute(job, context=None)
    if condition == "clean":
        assert result.succeeded and sent == [sender] and sorted(checked) == ["t1", "t2"]
    else:
        assert not result.succeeded and result.output["policy_blocked"] and not sent


def test_no_model_company_profile(lab, monkeypatch):
    from engine.llm import website_intake

    def forbidden():
        raise AssertionError("Evidence-only analysis must never call a model.")

    monkeypatch.setattr(website_intake, "build_llm_client", forbidden)
    url = "/api/onboarding/analyze-website"
    result = lab.post(url, json={
        "evidence_only": True,
        "product_blurb": "We sell payment automation software for fintech operations teams and finance directors.",
    })
    assert result.status_code == 200
    data = result.json()
    assert data["source"] == "evidence" and data["search_keywords"]
    assert lab.post(url, json={"evidence_only": True, "product_blurb": "X" * 1601}).status_code == 400


WATCHES = "/api/market/watches"


def modified(name, stamp=4000, **attrs):
    return job(guid=f"https://himalayas.app/companies/{name}/jobs/revenue-operations",
               companySlug=name, companyName=name.title(), pubDate=stamp, **attrs)


def test_watch_baseline_outage_update_review_and_shared_reads(lab):
    from cockpit.services import hiring_watches as track
    from engine.storage import open_storage
    import time

    store = lab.app.state.store
    now = int(time.time())
    at = [now]
    calls = []
    listings = [modified("first", now - 50, expiryDate=now + 8100)]

    def fetch(role, page):
        calls.append((role, page))
        if not listings:
            raise HiringUnavailable(400)
        return listings

    api = HiringFeed(fetch, lambda: at[0])
    run = lambda: track.run_one(store, source=api, clock=lambda: at[0])
    watch = {"role": "Sales", "action": "start"}
    assert lab.post(WATCHES, json={**watch, "role": "Custom"}).status_code == 422
    assert lab.post(WATCHES, json={**watch, "domain": "custom.test"}).status_code == 422
    assert lab.get(WATCHES).json()["watches"] == []
    assert lab.post(WATCHES, json=watch).is_success
    first = lab.get(WATCHES).json()["watches"][0]
    assert not first["ready"] and first["changes"] == []
    mine = dict(lab.headers)
    join(lab)
    assert lab.get(WATCHES).json()["watches"] == []
    assert lab.post(WATCHES, json=watch).is_success
    assert run() == {"state": "checked", "changes": 0}
    assert run() == {"state": "idle"} and calls == [("Sales", 1)]
    baseline = lab.get(WATCHES).json()["watches"][0]
    assert baseline["ready"] and baseline["changes"] == []
    assert baseline["generation"] != first["generation"]
    assert lab.post(WATCHES, json={**watch, "action": "stop", "generation": first["generation"]}).status_code == 409
    at[0] += 3600
    listings.clear()
    assert run()["state"] == "retry"
    second = lab.get(WATCHES).json()["watches"][0]
    assert second["retrying"] and second["revision"] == baseline["revision"] and second["checked"] == now
    at[0] += 400
    listings.extend([modified("first", now + 1, expiryDate=now+8100),
                     modified("other", now + 2, expiryDate=now+16000)])
    assert run()["changes"] == 2
    second = lab.get(WATCHES).json()["watches"][0]
    assert [i["reason"] for i in second["changes"]] == ["First seen in this watch", "Listing updated"]
    assert "not-for-output" not in str(second) and not second["retrying"]
    at[0] += 3600
    assert run()["changes"] == 0
    assert lab.post(WATCHES, json=watch).json()["watches"][0]["changes"] == second["changes"]
    ack = {**watch, "action": "review", "generation": second["generation"], "revision": second["revision"]}
    assert lab.post(WATCHES, json=ack).status_code == 409
    current = lab.get(WATCHES).json()["watches"][0]
    assert lab.post(WATCHES, json={**ack, "revision": current["revision"]}).json()["watches"][0]["changes"] == []
    assert lab.post(WATCHES, json={**ack, "action": "stop"}).json()["watches"] == []
    lab.headers.update(mine)
    assert len(lab.get(WATCHES).json()["watches"][0]["changes"]) == 2
    # Reopen through another SQLAlchemy engine. An expired item vanishes even before the next check.
    other, *_ = open_storage(store._holder.engine.url.render_as_string(hide_password=False))
    try:
        from engine.storage.sqlite import hiring_watches
        with other._holder.conn() as db:
            tid = db.scalar(hiring_watches.select().where(hiring_watches.c.generation == first["generation"]))
        assert len(track.read(other, tid, now=now + 8101)["watches"][0]["changes"]) == 1
    finally:
        other._holder.engine.dispose()
    assert lab.post(WATCHES, json={**watch, "action": "stop", "generation": first["generation"]}).json()["watches"] == []
    assert lab.get("/api/campaigns").json() == []
    at[0] += 3600
    assert run() == {"state": "idle"} and len(calls) == 4


def test_hiring_watch_atomic_claim_and_replacement(lab):
    from cockpit.services import hiring_watches as track
    from threading import Event

    store = lab.app.state.store
    role = "Software engineer"
    owner = "workspace-" + uuid4().hex
    track.change(store, owner, role, "start", now=100)
    ready, resume = Event(), Event()

    def fetch(topic, page):
        assert topic == role and page == 1
        ready.set()
        assert resume.wait(10)
        return [job()]

    run = lambda: track.run_one(store, source=HiringFeed(fetch, lambda: 100), clock=lambda: 100)
    with ThreadPoolExecutor(2) as pool:
        task = pool.submit(run)
        try:
            assert ready.wait(10)
            assert run() == {"state": "idle"}
            generation = track.read(store, owner, now=100)["watches"][0]["generation"]
            assert track.change(store, owner, role, "stop", generation)
            assert track.change(store, owner, role, "start", now=100)
        finally:
            resume.set()
        assert task.result()["state"] == "superseded"
    assert not track.read(store, owner, now=100)["watches"][0]["ready"]
    assert run() == {"state": "checked", "changes": 0}
    current = track.read(store, owner, now=100)["watches"][0]
    assert not track.change(store, owner, role, "stop", generation)
    assert track.change(store, owner, role, "stop", current["generation"])


def test_watch_task_disabled_idle_and_heartbeat(lab, monkeypatch):
    from importlib import import_module
    from cockpit.services import hiring_watches as track
    module = import_module("engine.worker.celery_app")
    store = lab.app.state.store
    monkeypatch.setattr(module, "_worker_storage", lambda _: (store,))
    monkeypatch.delenv("AUTOREACH_HIRING_WATCHES", raising=False)
    assert module.check_hiring_watches.run()["state"] == "disabled"
    monkeypatch.setenv("AUTOREACH_HIRING_WATCHES", "true")
    monkeypatch.setenv("AUTOREACH_ENGINE_PAUSED", "1")
    assert module.check_hiring_watches.run()["state"] == "disabled"
    monkeypatch.setenv("AUTOREACH_ENGINE_PAUSED", "0")
    assert module.check_hiring_watches.run()["state"] == "idle"
    assert lab.get(WATCHES).json()["online"]
    assert track.read(store, "empty", now=int(store.get_kv(track.HEARTBEAT))+180)["online"] is False


PANELS = "/api/evidence/panels"
REPORT = "/api/evidence/observe"


def test_panel_records_independent_slots_once_preserves_unknowns_and_stops(lab, monkeypatch):
    from engine.storage import evidence
    from datetime import timedelta
    seed = {"label": "A-01", "counts": {"gmail": 2, "microsoft365": 2, "other": 1}, "consent": True}
    assert lab.post(PANELS, json={**seed, "consent": False}).status_code == 400
    for bad in ({"gmail": 0}, {"workspace": 50, "gmail": 1}, {"invented": 4}, {"gmail": True}):
        assert lab.post(PANELS, json={**seed, "counts": bad}).status_code in (409, 422)
    created = lab.post(PANELS, json=seed).json()
    assert lab.post(PANELS, json=seed).json() == created
    assert lab.post(PANELS, json={**seed, "counts": {"gmail": 3}}).status_code == 409
    def panel():
        result = lab.get(PANELS)
        assert result.headers["Cache-Control"] == "no-store"
        assert "@" not in result.text
        return result.json()["panels"][0]
    assert panel()["totals"]["unreported"] == 5
    slots = panel()["slots"]
    def reply(idx, folder):
        return {"code": slots[idx]["link"], "provider": slots[idx]["provider"], "observed": True, "folder": folder}
    assert lab.post(REPORT, json={**reply(0, "inbox"), "provider": "other"}).status_code == 409
    assert lab.post(REPORT, json={**reply(0, "inbox"), "observed": False}).status_code == 409
    assert lab.post(REPORT, json={**reply(0, "inbox"), "email": "private@example.test"}).status_code == 422
    barrier = Barrier(4)
    def submit(_):
        barrier.wait(timeout=20)
        return lab.post(REPORT, json=reply(0, "inbox")).status_code
    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(submit, range(4))) == [200, 409, 409, 409]
    auth = dict(lab.headers)
    del lab.headers["Authorization"]
    assert lab.get(PANELS).status_code in (401, 403)
    for i, folder in enumerate(("secondary", "spam", "missing"), 1):
        assert lab.post(REPORT, json=reply(i, folder)).json() == {"recorded": True}
    lab.headers.update(auth)
    summary = panel()
    assert summary["totals"] == {"planned": 5, "reported": 4, "inbox": 1, "secondary": 1, "unreported": 1,
        "spam": 1, "missing": 1, "elsewhere": 0, "inbox_min": 2, "inbox_max": 3}
    assert summary["providers"][0]["inbox_min"] == 2 and summary["providers"][1]["inbox_max"] == 0
    assert summary["slots"][0]["link"] is None
    close = PANELS + "/" + created["id"] + "/close"
    join(lab)
    assert lab.get(PANELS).json() == {"panels": []}
    assert lab.post(close).status_code == 404
    lab.headers.update(auth)
    assert lab.post(close).is_success
    assert lab.post(REPORT, json=reply(4, "inbox")).status_code == 409
    assert panel()["totals"] == summary["totals"] and not panel()["slots"][4]["link"]
    assert lab.post(PANELS, json={**seed, "label": "A-02"}).is_success
    slots = panel()["slots"]
    future = evidence.now() + timedelta(days=8)
    monkeypatch.setattr(evidence, "now", lambda: future)
    assert lab.post(REPORT, json=reply(1, "inbox")).status_code == 409
    assert not panel()["open"] and panel()["totals"]["unreported"] == 5
    assert lab.get("/api/campaigns").json() == []


def test_pilot_request_is_reversible_scope_interest_only(lab):
    from engine.storage.evidence import current_requests
    path = "/api/evidence/pilot"
    store = lab.app.state.store
    original = current_requests(store)
    state = lab.get(path).json()
    assert state["requested_at"] is None
    assert lab.post(path, json={"interested": True, "offer": "other"}).status_code == 409
    body = {"interested": True, "offer": state["offer"]}
    recorded = lab.post(path, json=body).json()
    assert recorded["requested_at"] and "@" not in str(recorded)
    assert lab.post(path, json=body).json() == recorded
    assert current_requests(store) == original + 1
    before = lab.get("/api/auth/me").json()
    assert any(row["email"] == before["email"] for row in current_requests(store, contacts=True))
    engine = store._holder.engine
    if engine.dialect.name == "postgresql":
        from engine.pilot_requests import report
        summary = report(engine.url)
        assert summary == {"offer": state["offer"], "active_requests": original + 1}
        assert any(row["email"] == before["email"] for row in report(engine.url, contacts=True)["requests"])
    auth = dict(lab.headers)
    join(lab)
    assert lab.get(path).json() == state
    fail = {**body, "interested": False}
    assert lab.post(path, json=fail).json() == state
    assert current_requests(store) == original + 1
    lab.headers.update(auth)
    assert lab.post(path, json=fail).json() == state
    assert current_requests(store) == original
    if engine.dialect.name == "postgresql":
        assert report(engine.url)["active_requests"] == original
        assert before["email"] not in str(report(engine.url, contacts=True))
    assert before["plan"] == lab.get("/api/auth/me").json()["plan"]
    assert lab.get("/api/campaigns").json() == []


def test_operator_queue_no_implicit_database_no_piped_contacts(monkeypatch, capsys):
    from engine.pilot_requests import main
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit) as error:
        main([])
    assert error.value.code == 2
    assert "DATABASE_URL" in capsys.readouterr().err
    with pytest.raises(SystemExit) as error:
        main(["--contacts"])
    assert error.value.code == 2
    assert "interactive terminal" in capsys.readouterr().err
    monkeypatch.setenv("DATABASE_URL", "not-a-connection-string")
    with pytest.raises(SystemExit) as error:
        main([])
    assert error.value.code == 1
    assert "not-a-connection-string" not in capsys.readouterr().err


def test_segment_results_count_a_recipient_once_and_exclude_unknown_and_cancelled(lab):
    from datetime import timedelta
    from engine.core.types import Job, JobKind
    from engine.storage.sqlite import delivery_reservations
    store, ops = lab.app.state.store, lab.app.state.ops
    path = "/api/evidence/results"
    def summary():
        res = lab.get(path)
        assert res.status_code == 200 and "@" not in res.text
        return res.json()["segments"]
    assert not summary()
    def reserve(outcome):
        job = Job(id=uuid4().hex, engagement_id=cid, agent_id="agent", kind=JobKind.EMAIL_SEND,
                  prospect_id=person.id, payload={})
        store.save_job(job)
        with store._holder.conn() as db:
            db.execute(delivery_reservations.insert().values(
                job_id=job.id, engagement_id=cid, outcome=outcome, created_at=datetime.now(timezone.utc)))
    cid = save(lab, brief()).split("/")[-1]
    person, = store.list_prospects(cid)
    reserve("unknown")
    ops.record_reply(engagement_id=cid, prospect_id=person.id, classification="interested", snippet="before")
    assert not summary()
    reserve("accepted")
    reserve("accepted")
    one, = summary()
    assert one["accepted"] == 1 and one["sends"] == 2 and not one["interested"]
    for kind in ("auto", "out_of_office", "needs_review"):
        ops.record_reply(engagement_id=cid, prospect_id=person.id, classification=kind, snippet="test")
    assert summary()[0]["classified"] == 0
    for _ in range(2):
        reply = ops.record_reply(engagement_id=cid, prospect_id=person.id, classification="interested", snippet="later")
    meeting = ops.book_meeting(engagement_id=cid, prospect_id=person.id, reply_id=reply.id,
                               scheduled_for=datetime.now(timezone.utc) + timedelta(days=1))
    assert summary()[0]["meetings"] == 1
    ops.update_meeting_status(meeting.id, status="cancelled")
    cid = save(lab, brief()).split("/")[-1]
    person, = store.list_prospects(cid)
    reserve("accepted")
    assert summary() == [dict(source="hiring", segment="Operations", sends=3, campaigns=2, accepted=1, classified=1,
                              interested=1, review=1, meetings=0, qualified=0, opt_outs=0)]
    join(lab)
    assert summary() == []


def test_removal_is_private_repeatable_and_separate_from_pilot(lab):
    from engine.pilot_requests import report
    from engine.storage.evidence import current_requests
    path = "/api/evidence/removal"
    store = lab.app.state.store
    engine = store._holder.engine
    pg = engine.dialect.name == "postgresql"
    if pg:
        count = report(engine.url, removals=True)["active_requests"]
    original = current_requests(store)
    before = lab.get("/api/auth/me").json()
    assert lab.get(path).json() == {"requested_at": None}
    assert lab.post(path, json={"confirmed": False}).status_code == 400
    assert lab.post(path, json={"confirmed": True, "email": "nobody@example.test"}).status_code == 422
    saved = lab.post(path, json={"confirmed": True})
    assert saved.status_code == 200 and saved.headers["cache-control"] == "no-store"
    assert saved.json()["requested_at"] and "@" not in saved.text
    assert lab.post(path, json={"confirmed": True}).json() == saved.json()
    assert lab.get(path).json() == saved.json()
    assert lab.get("/api/auth/me").json()["email"] == before["email"]
    assert current_requests(store) == original
    if pg:
        assert report(engine.url, removals=True) == {"queue":"data-removal","active_requests":count+1}
        assert any(r["email"] == before["email"] for r in report(engine.url, removals=True, contacts=True)["requests"])
        assert before["email"] not in str(report(engine.url, contacts=True))
    lab.headers.pop("Authorization")
    assert lab.get(path).status_code in (401,403)
    join(lab)
    assert lab.get(path).json() == {"requested_at": None}
