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
