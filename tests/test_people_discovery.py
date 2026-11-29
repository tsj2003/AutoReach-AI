"""ICP people discovery fills a campaign without CSV or invented VPs."""

from __future__ import annotations

from fastapi.testclient import TestClient

from engine.services.apollo_spider_engine import (
    build_icp_dork_queries,
    parse_linkedin_dork_snippet,
    _parse_ddg_reader_markdown,
)
from engine.services.people_discovery import (
    DiscoveredBuyer,
    PeopleDiscoveryResult,
    discover_people_for_icp,
    icp_from_engagement,
    persist_discovered_people,
    run_campaign_people_discovery,
)


MOCK_SPIDER_PEOPLE = [
    {
        "first_name": "Priya",
        "last_name": "Rao",
        "full_name": "Priya Rao",
        "title": "VP Sales",
        "company_name": "Northwind Analytics",
        "company_domain": "northwind.io",
        "location": "Austin, TX",
        "linkedin_url": "https://www.linkedin.com/in/priya-rao-gtm",
        "discovery_source": "duckduckgo_linkedin_dork",
        "discovery_query": 'site:linkedin.com/in/ "VP Sales" "B2B SaaS"',
    },
    {
        "first_name": "Jonah",
        "last_name": "Kim",
        "full_name": "Jonah Kim",
        "title": "Head of Revenue",
        "company_name": "Harbor Labs",
        "company_domain": "harborlabs.com",
        "location": "San Francisco, CA",
        "linkedin_url": "https://www.linkedin.com/in/jonah-kim-rev",
        "discovery_source": "bing_rss_linkedin_dork",
        "discovery_query": 'site:linkedin.com/in/ "Head of Revenue"',
    },
]


class FakeSpider:
    def __init__(self, people=None):
        self.people = list(people or [])
        self.calls = []

    def discover_icp_people(self, **kwargs):
        self.calls.append(kwargs)
        return list(self.people)


def _auth_client(tmp_path):
    from cockpit import create_app

    app = create_app(db_url=f"sqlite:///{tmp_path / 'people_disc.db'}")
    client = TestClient(app, raise_server_exceptions=True)
    res = client.post(
        "/api/auth/signup",
        json={
            "email": "founder@acme-discovery.test",
            "password": "Password1!",
            "full_name": "Ada Founder",
            "company_name": "Acme Discovery",
        },
    )
    assert res.status_code == 200, res.text
    return client, {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_icp_queries_search_the_title_before_stacking_filters():
    queries = build_icp_dork_queries(
        ["Head of AI", "ML Lead"],
        ["AI benchmarks"],
        ["Legal", "Accounting"],
        [],
    )
    assert queries[0] == 'site:linkedin.com/in/ "Head of AI"'
    assert queries[1] == 'site:linkedin.com/in/ "ML Lead"'
    assert all("Legal" not in q and "Accounting" not in q for q in queries)
    assert queries[-1] == 'site:linkedin.com/in/ "Head of AI" "AI benchmarks"'


def test_reader_markdown_parses_real_public_profiles_without_inventing_names():
    markdown = """
## [Dr. Ajay Singh - Associate Vice President and Head of AI @ HCLTech](https://duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.linkedin.com%2Fin%2Fajaysinghyadava&rut=abc)
[Associate Vice President and Head of AI @ HCLTech. Location: Bengaluru.](https://duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.linkedin.com%2Fin%2Fajaysinghyadava)
## [Joe Head - Head of AI | LinkedIn](https://duckduckgo.com/l/?uddg=https%3A%2F%2Fuk.linkedin.com%2Fin%2Fjoehead1&rut=def)
[Head of AI. Location: London.](https://duckduckgo.com/l/?uddg=https%3A%2F%2Fuk.linkedin.com%2Fin%2Fjoehead1)
"""
    leads = _parse_ddg_reader_markdown(markdown, invent_missing_title=False)
    assert len(leads) == 2
    assert leads[0]["full_name"] == "Ajay Singh"
    assert leads[0]["title"].startswith("Associate Vice President")
    assert leads[0]["company_name"].startswith("HCLTech")
    assert leads[0]["company_domain"] == "hcltech.com"
    assert leads[0]["linkedin_url"] == "https://www.linkedin.com/in/ajaysinghyadava"
    assert leads[0]["discovery_source"] == "duckduckgo_reader_linkedin"
    assert leads[1]["full_name"] == "Joe Head"
    assert leads[1]["company_domain"] == ""
    assert leads[1]["last_name"] != "Leader"


def test_missing_company_does_not_invent_a_domain():
    parsed = parse_linkedin_dork_snippet(
        title_text="Ada Lovelace - Head of AI | LinkedIn",
        url="https://www.linkedin.com/in/ada-lovelace",
        snippet_text="Works on AI systems.",
        invent_missing_title=False,
        fallback_location="",
    )
    assert parsed is not None
    assert parsed["full_name"] == "Ada Lovelace"
    assert parsed["company_domain"] == ""
    assert parsed["location"] == ""


def test_discover_people_for_icp_uses_mocked_spider_and_skips_fake_vps():
    spider = FakeSpider(MOCK_SPIDER_PEOPLE)
    result = discover_people_for_icp(
        job_titles=["VP Sales", "Head of Revenue"],
        search_keywords=["outbound", "intent"],
        industries=["B2B SaaS"],
        locations=["United States"],
        max_results=20,
        spider=spider,
        resolve_emails=False,
        crawl_team_pages=False,
    )
    assert result.status == "complete"
    assert len(result.people) == 2
    assert result.people[0].linkedin_url.endswith("/priya-rao-gtm")
    assert result.people[1].email == ""
    assert spider.calls and spider.calls[0]["invent_missing_title"] is False
    names = " ".join(p.full_name for p in result.people).lower()
    assert "alex rivera" not in names
    assert "eileen" not in names


def test_discover_people_empty_icp_is_honest_not_fake_vps():
    result = discover_people_for_icp(
        job_titles=[],
        search_keywords=[],
        industries=[],
        max_results=20,
        spider=FakeSpider([{"full_name": "Should Not Appear", "linkedin_url": "https://www.linkedin.com/in/nope"}]),
        resolve_emails=False,
        crawl_team_pages=False,
    )
    assert result.status == "needs_icp"
    assert result.people == []
    assert "blurb" in result.message.lower() or "titles" in result.message.lower()


def test_icp_from_engagement_uses_description_when_lists_empty():
    class Eng:
        icp_description = "VP Sales at B2B SaaS using intent data"
        metadata = {}
        icp_filters = {}

    icp = icp_from_engagement(Eng())
    assert icp["job_titles"] == []
    assert icp["search_keywords"] == ["VP Sales at B2B SaaS using intent data"]


def test_icp_from_engagement_ignores_generic_description():
    class Eng:
        icp_description = "unknown"
        metadata = {}
        icp_filters = {}

    icp = icp_from_engagement(Eng())
    assert icp["search_keywords"] == []
    assert icp["job_titles"] == []


def test_pytest_does_not_live_spider_without_stub():
    result = discover_people_for_icp(
        job_titles=["VP Sales"],
        search_keywords=["outbound"],
        industries=["B2B SaaS"],
        spider=None,
        resolve_emails=False,
        crawl_team_pages=False,
    )
    assert result.status == "empty"
    assert result.people == []
    assert "alex rivera" not in result.message.lower()


def test_discover_people_zero_spider_hits_stays_empty():
    result = discover_people_for_icp(
        job_titles=["Director of Billing"],
        search_keywords=["invoicing"],
        industries=["Retail"],
        spider=FakeSpider([]),
        resolve_emails=False,
        crawl_team_pages=False,
    )
    assert result.status == "empty"
    assert result.people == []
    assert "invent" not in result.message.lower()


def test_campaign_create_persists_mocked_spider_results(tmp_path, monkeypatch):
    def fake_discover(**kwargs):
        assert "VP Sales" in kwargs["job_titles"]
        assert "intent data" in kwargs["search_keywords"]
        return PeopleDiscoveryResult(
            people=[
                DiscoveredBuyer(
                    first_name="Priya",
                    last_name="Rao",
                    full_name="Priya Rao",
                    title="VP Sales",
                    company="Northwind Analytics",
                    company_domain="northwind.io",
                    linkedin_url="https://www.linkedin.com/in/priya-rao-gtm",
                    email="priya.rao@northwind.io",
                    discovery_source="duckduckgo_linkedin_dork",
                ),
                DiscoveredBuyer(
                    first_name="Jonah",
                    last_name="Kim",
                    full_name="Jonah Kim",
                    title="Head of Revenue",
                    company="Harbor Labs",
                    company_domain="harborlabs.com",
                    linkedin_url="https://www.linkedin.com/in/jonah-kim-rev",
                    email="",
                    discovery_source="bing_rss_linkedin_dork",
                ),
            ],
            status="complete",
            message="Found 2 buyers from public people search.",
            cap=20,
        )

    monkeypatch.setattr("engine.services.people_discovery.discover_people_for_icp", fake_discover)
    client, headers = _auth_client(tmp_path)
    created = client.post(
        "/api/campaigns",
        headers=headers,
        json={
            "customer_name": "Gojiberry-style Agent",
            "offer": "Intent outbound",
            "icp_description": "VP Sales at B2B SaaS using intent data",
            "target_job_titles": ["VP Sales", "Head of Revenue"],
            "search_keywords": ["intent data", "outbound"],
            "target_industries": ["B2B SaaS"],
            "target_locations": ["United States"],
            "auto_discover_people": True,
            "discovery_cap": 20,
        },
    )
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    disc = created.json().get("people_discovery") or {}
    assert disc.get("status") == "complete"
    assert disc.get("created", disc.get("found")) == 2

    contacts = client.get(f"/api/contacts?campaign_id={campaign_id}", headers=headers)
    assert contacts.status_code == 200
    rows = contacts.json()["data"]
    assert len(rows) == 2
    by_name = {r["full_name"]: r for r in rows}
    assert by_name["Priya Rao"]["email"] == "priya.rao@northwind.io"
    assert by_name["Jonah Kim"]["email"] in (None, "")
    assert by_name["Jonah Kim"]["linkedin_url"] == "https://www.linkedin.com/in/jonah-kim-rev"
    assert not any("alex rivera" in (r.get("full_name") or "").lower() for r in rows)
    assert not any((r.get("title") or "") == "VP of Growth" and "stripe" in (r.get("company") or "").lower() for r in rows)


def test_launch_with_icp_description_only_fills_contacts(tmp_path, monkeypatch):
    def fake_discover(**kwargs):
        assert "VP Sales at B2B SaaS using intent data" in kwargs["search_keywords"]
        return PeopleDiscoveryResult(
            people=[
                DiscoveredBuyer(
                    first_name="Priya",
                    last_name="Rao",
                    full_name="Priya Rao",
                    title="VP Sales",
                    company="Northwind Analytics",
                    company_domain="northwind.io",
                    linkedin_url="https://www.linkedin.com/in/priya-rao-gtm",
                    email="priya.rao@northwind.io",
                )
            ],
            status="complete",
            message="Found 1 buyers from public people search.",
            cap=20,
        )

    monkeypatch.setattr("engine.services.people_discovery.discover_people_for_icp", fake_discover)
    client, headers = _auth_client(tmp_path)
    created = client.post(
        "/api/campaigns",
        headers=headers,
        json={
            "customer_name": "Description-only Agent",
            "offer": "Intent outbound",
            "icp_description": "VP Sales at B2B SaaS using intent data",
            "auto_discover_people": True,
        },
    )
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    assert created.json()["people_discovery"]["status"] == "complete"
    rows = client.get(f"/api/contacts?campaign_id={campaign_id}", headers=headers).json()["data"]
    assert len(rows) == 1
    assert rows[0]["full_name"] == "Priya Rao"
    assert rows[0]["email"] == "priya.rao@northwind.io"


def test_campaign_create_without_titles_does_not_invent_vps(tmp_path):
    client, headers = _auth_client(tmp_path)
    created = client.post(
        "/api/campaigns",
        headers=headers,
        json={
            "customer_name": "Empty ICP Agent",
            "offer": "O",
            "icp_description": "unknown",
            "auto_discover_people": True,
        },
    )
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    disc = created.json().get("people_discovery") or {}
    assert disc.get("status") in {"needs_icp", "empty", "queued"}
    contacts = client.get(f"/api/contacts?campaign_id={campaign_id}", headers=headers).json()["data"]
    assert contacts == []
    summary = client.get(f"/api/contacts/summary?campaign_id={campaign_id}", headers=headers).json()
    assert summary["total"] == 0
    assert "titles" in (summary.get("people_discovery") or {}).get("message", disc.get("message", "")).lower() or \
        "blurb" in (summary.get("people_discovery") or {}).get("message", disc.get("message", "")).lower()


def test_discover_people_endpoint_reruns_with_mocked_spider(tmp_path, monkeypatch):
    calls = {"n": 0}

    def fake_discover(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return PeopleDiscoveryResult(status="empty", message="No public buyers matched this ICP. Add a product blurb or titles and try again.", cap=20)
        return PeopleDiscoveryResult(
            people=[
                DiscoveredBuyer(
                    first_name="Sam",
                    last_name="Ortiz",
                    full_name="Sam Ortiz",
                    title="Director of Billing",
                    company="Shopkeep",
                    company_domain="shopkeep.test",
                    linkedin_url="https://www.linkedin.com/in/sam-ortiz-billing",
                    email="",
                )
            ],
            status="complete",
            message="Found 1 buyers from public people search.",
            cap=20,
        )

    monkeypatch.setattr("engine.services.people_discovery.discover_people_for_icp", fake_discover)
    client, headers = _auth_client(tmp_path)
    created = client.post(
        "/api/campaigns",
        headers=headers,
        json={
            "customer_name": "Retail Billing Agent",
            "offer": "Invoicing",
            "icp_description": "Directors of billing at retail",
            "target_job_titles": ["Director of Billing"],
            "search_keywords": ["invoicing"],
            "auto_discover_people": True,
        },
    )
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    assert created.json()["people_discovery"]["status"] == "empty"
    assert client.get(f"/api/contacts?campaign_id={campaign_id}", headers=headers).json()["data"] == []

    rerun = client.post(
        f"/api/campaigns/{campaign_id}/discover-people",
        headers=headers,
        json={"job_titles": ["Director of Billing"], "search_keywords": ["invoicing"]},
    )
    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["created_count"] == 1
    rows = client.get(f"/api/contacts?campaign_id={campaign_id}", headers=headers).json()["data"]
    assert len(rows) == 1
    assert rows[0]["full_name"] == "Sam Ortiz"
    assert rows[0]["linkedin_url"] == "https://www.linkedin.com/in/sam-ortiz-billing"
    assert not rows[0]["email"]


def test_persist_caps_first_run_at_twenty(tmp_path):
    from cockpit import create_app
    from engine.auth.jwt_handler import decode_jwt

    app = create_app(db_url=f"sqlite:///{tmp_path / 'cap.db'}")
    store = app.state.store
    ops = app.state.ops
    client = TestClient(app, raise_server_exceptions=True)
    signup = client.post(
        "/api/auth/signup",
        json={"email": "cap@test.io", "password": "Password1!", "company_name": "Cap Co"},
    )
    tenant_id = decode_jwt(signup.json()["access_token"])["tenant_id"]
    eng = ops.create_engagement(customer_name="Cap", offer="O", icp_description="I")
    store.save_engagement(eng, tenant_id=tenant_id)
    people = [
        DiscoveredBuyer(
            first_name=f"Lead{i}",
            last_name="Buyer",
            full_name=f"Lead{i} Buyer",
            title="VP Sales",
            company=f"Co{i}",
            company_domain=f"co{i}.example",
            linkedin_url=f"https://www.linkedin.com/in/lead-{i}-buyer",
        )
        for i in range(40)
    ]
    result = persist_discovered_people(
        store,
        tenant_id=tenant_id,
        campaign_id=eng.id,
        people=people,
        cap=20,
        plan="pro",
    )
    assert result["created"] == 20
    saved = list(store.list_prospects(eng.id, limit=100))
    assert len(saved) == 20


def test_run_campaign_discovery_with_spider_stub(tmp_path):
    from engine.auth.jwt_handler import decode_jwt

    client, headers = _auth_client(tmp_path)
    token = headers["Authorization"].split(" ", 1)[1]
    tenant_id = decode_jwt(token)["tenant_id"]
    created = client.post(
        "/api/campaigns",
        headers=headers,
        json={
            "customer_name": "Run",
            "offer": "O",
            "icp_description": "I",
            "target_job_titles": ["VP Sales"],
            "auto_discover_people": False,
        },
    )
    campaign_id = created.json()["id"]
    store = client.app.state.store
    result = run_campaign_people_discovery(
        store,
        tenant_id=tenant_id,
        campaign_id=campaign_id,
        cap=20,
        spider=FakeSpider(MOCK_SPIDER_PEOPLE),
        resolve_emails=False,
        crawl_team_pages=False,
    )
    assert result["status"] == "complete"
    assert result["created"] == 2
    prospects = list(store.list_prospects(campaign_id, limit=50))
    assert len(prospects) == 2
    assert {p.full_name for p in prospects} == {"Priya Rao", "Jonah Kim"}


def test_find_buyers_starts_in_process_instead_of_the_tick_queue(monkeypatch):
    """Live Find buyers must not wait on the engine queue, which stays full of ticks."""
    from datetime import datetime, timedelta, timezone

    from engine.core.types import Engagement
    from engine.services import people_discovery as pd

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    spawned = {}

    def fake_spawn(store, *, tenant_id, campaign_id, cap):
        spawned["campaign_id"] = campaign_id
        spawned["tenant_id"] = tenant_id
        spawned["cap"] = cap

    monkeypatch.setattr(pd, "_spawn_people_discovery", fake_spawn)

    class MemStore:
        def __init__(self):
            self.eng = Engagement(
                id="eng_find",
                customer_name="Mercor",
                offer="Hire",
                icp_description="Heads of AI",
                metadata={},
            )

        def get_engagement(self, campaign_id, tenant_id=None):
            return self.eng if campaign_id == self.eng.id else None

        def save_engagement(self, eng, tenant_id=None):
            self.eng = eng

    store = MemStore()
    result = pd.kickoff_campaign_people_discovery(
        store, tenant_id="ten_1", campaign_id="eng_find", cap=20
    )
    assert result["status"] == "queued"
    assert spawned == {"campaign_id": "eng_find", "tenant_id": "ten_1", "cap": 20}
    assert store.eng.metadata["people_discovery"]["status"] == "queued"

    # A fresh running job is not started twice.
    store.eng = store.eng.__class__(
        **{
            **store.eng.__dict__,
            "metadata": {
                "people_discovery": {
                    "status": "running",
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "message": "Finding buyers from your ICP…",
                }
            },
        }
    )
    spawned.clear()
    again = pd.kickoff_campaign_people_discovery(
        store, tenant_id="ten_1", campaign_id="eng_find", cap=20
    )
    assert again["status"] == "running"
    assert spawned == {}

    # A job stuck for longer than the fresh window can be started again.
    store.eng = store.eng.__class__(
        **{
            **store.eng.__dict__,
            "metadata": {
                "people_discovery": {
                    "status": "running",
                    "updated_at": (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(),
                }
            },
        }
    )
    pd.kickoff_campaign_people_discovery(
        store, tenant_id="ten_1", campaign_id="eng_find", cap=20
    )
    assert spawned["campaign_id"] == "eng_find"


def test_apollo_search_keeps_returned_people_and_drops_blank_rows():
    from engine.enrichment.providers import ApolloProvider

    def http_search(url, body, headers):
        assert "mixed_people/api_search" in url
        assert body["person_titles"] == ["VP Sales"]
        assert headers["x-api-key"] == "test-key"
        return {
            "people": [
                {
                    "id": "p1",
                    "first_name": "Priya",
                    "last_name_obfuscated": "R***",
                    "title": "VP Sales",
                    "organization": {"name": "Northwind", "primary_domain": "northwind.io"},
                    "city": "Austin",
                    "state": "Texas",
                    "country": "United States",
                },
                {"id": "", "first_name": ""},
            ]
        }

    result = ApolloProvider(api_key="test-key", http_search=http_search).search_people(
        job_titles=["VP Sales"],
        industries=["software"],
        locations=["United States"],
        max_results=10,
    )
    assert result["status"] == "complete"
    assert len(result["people"]) == 1
    assert result["people"][0]["apollo_id"] == "p1"
    assert result["people"][0]["company_domain"] == "northwind.io"
    assert result["people"][0]["last_name"] == "R***"


def test_apollo_search_missing_key_returns_no_people():
    from engine.enrichment.providers import ApolloProvider

    result = ApolloProvider(api_key="").search_people(job_titles=["VP Sales"])
    assert result["status"] == "not_configured"
    assert result["people"] == []


def test_discover_uses_injected_search_and_does_not_invent_a_second_person():
    def search(**kwargs):
        assert kwargs["job_titles"] == ["VP Sales"]
        return {
            "status": "complete",
            "message": "Found 1 buyers from Apollo.",
            "people": [
                {
                    "first_name": "Priya",
                    "last_name": "Rao",
                    "full_name": "Priya Rao",
                    "title": "VP Sales",
                    "company_name": "Northwind",
                    "company_domain": "northwind.io",
                    "apollo_id": "p1",
                    "linkedin_url": "",
                    "discovery_source": "apollo_people_search",
                }
            ],
        }

    result = discover_people_for_icp(
        job_titles=["VP Sales"],
        people_search=search,
        resolve_emails=False,
        crawl_team_pages=False,
    )
    assert result.status == "complete"
    assert [p.full_name for p in result.people] == ["Priya Rao"]
    assert "alex rivera" not in result.people[0].full_name.lower()


def test_discover_not_connected_stays_empty():
    def search(**kwargs):
        return {"status": "not_configured", "people": [], "message": "Lead search is not connected."}

    result = discover_people_for_icp(
        job_titles=["VP Sales"],
        people_search=search,
        resolve_emails=False,
    )
    assert result.status == "not_configured"
    assert result.people == []
    assert "not connected" in result.message.lower()
