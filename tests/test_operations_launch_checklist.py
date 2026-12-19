from fastapi.testclient import TestClient
from unittest.mock import AsyncMock, patch


def _auth_app(tmp_path):
    from cockpit import create_app

    app = create_app(db_url=f"sqlite:///{tmp_path / 'launch_api.db'}")
    client = TestClient(app, raise_server_exceptions=True)
    response = client.post(
        "/api/auth/signup",
        json={
            "email": "launch@example.com",
            "password": "Password1!",
            "company_name": "Launch Ops",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return app, client, body["tenant_id"], {"Authorization": f"Bearer {body['access_token']}"}


def _save_campaign(app, tenant_id, *, ready=False):
    from engine.auth.mailbox_models import Mailbox
    from engine.core.types import Agent, Engagement

    metadata = {}
    monthly_budget_cents = None
    if ready:
        metadata = {
            "client_cure": "Turns fresh funding rounds into qualified sales meetings.",
            "deliverability_preflight": {"is_safe_to_send": True, "domain": "example.com"},
            "signal_matrix": {"allowed_signal_types": ["funding_round"]},
        }
        monthly_budget_cents = 500000
        _save_ready_mailbox(app, tenant_id)

    engagement = Engagement(
        id="cmp_launch",
        customer_name="Launch Campaign",
        offer="Outcome engine",
        icp_description="B2B founders",
        monthly_budget_cents=monthly_budget_cents,
        status="paused",
        metadata=metadata,
    )
    app.state.store.save_engagement(engagement, tenant_id=tenant_id)
    if ready:
        from engine.core.types import Prospect
        app.state.store.save_prospect(
            Prospect(
                id="p_launch_contact",
                engagement_id=engagement.id,
                email="prospect@example.com",
                full_name="Pilot Prospect",
                company="Example Co",
            ),
            tenant_id=tenant_id,
        )
        app.state.store.save_agent(
            Agent(
                id="agt_launch",
                engagement_id=engagement.id,
                runner_kind="outbound.v1",
                config={"hitl_threshold": 50},
            ),
            tenant_id=tenant_id,
        )
    return engagement.id


def _save_ready_mailbox(app, tenant_id):
    from engine.adapters.google_scopes import GMAIL_READONLY, GMAIL_SEND
    from engine.auth.mailbox_models import Mailbox

    app.state.store.save_mailbox(Mailbox(
        id="mbx_launch", tenant_id=tenant_id, email_address="ops@example.com",
        credentials_json={"refresh_token": "fixture", "scopes": [GMAIL_READONLY, GMAIL_SEND]},
    ))


def test_launch_checklist_blocks_unsafe_campaign(tmp_path):
    app, client, tenant_id, headers = _auth_app(tmp_path)
    campaign_id = _save_campaign(app, tenant_id, ready=False)

    response = client.get(
        f"/api/operations/campaigns/{campaign_id}/launch-checklist",
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["is_launch_ready"] is False
    failed_keys = {item["key"] for item in data["items"] if not item["passed"]}
    assert {"dns_preflight", "mailbox_ready", "budget_guardrail", "signal_matrix", "hitl_configured", "contactable_prospects"} <= failed_keys
    assert "client_cure" not in failed_keys  # The existing campaign offer is enough.

    activate = client.post(
        f"/api/operations/campaigns/{campaign_id}/activate",
        headers=headers,
    )
    assert activate.status_code == 409


def test_launch_checklist_activates_ready_campaign(tmp_path):
    app, client, tenant_id, headers = _auth_app(tmp_path)
    campaign_id = _save_campaign(app, tenant_id, ready=True)

    url = f"/api/operations/campaigns/{campaign_id}/activate"
    assert client.post(url, headers=headers).status_code == 409
    assert client.post(url, headers=headers, json={"permission_confirmed": True, "contact_count": 2}).status_code == 409
    assert app.state.store.get_engagement(campaign_id).status == "paused"
    assert client.post(url, headers=headers, json={"permission_confirmed": True, "contact_count": 1}).status_code == 409
    response = client.post(url, headers=headers, json={
        "permission_confirmed": True, "contact_count": 1,
        "audience_revision": app.state.store.audience_revision(campaign_id),
    })

    assert response.status_code == 200
    assert response.json()["is_launch_ready"] is True
    assert app.state.store.get_engagement(campaign_id, tenant_id=tenant_id).status == "active"


@patch("cockpit.api.operations.DeliverabilityPreflight.verify_domain", new_callable=AsyncMock)
def test_campaign_preflight_endpoint_stamps_campaign_metadata(mock_verify, tmp_path):
    from cockpit.services.preflight import PreflightResult

    mock_verify.return_value = PreflightResult(is_safe_to_send=True, failure_reasons=[])
    app, client, tenant_id, headers = _auth_app(tmp_path)
    campaign_id = _save_campaign(app, tenant_id, ready=False)

    response = client.post(
        f"/api/operations/campaigns/{campaign_id}/deliverability-preflight",
        headers=headers,
        json={"domain": "Outbound.Example."},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["tenant_id"] == tenant_id
    assert data["campaign_id"] == campaign_id
    assert data["domain"] == "outbound.example"
    assert data["is_safe_to_send"] is True
    mock_verify.assert_awaited_once_with("outbound.example")

    engagement = app.state.store.get_engagement(campaign_id, tenant_id=tenant_id)
    preflight = engagement.metadata["deliverability_preflight"]
    assert preflight["domain"] == "outbound.example"
    assert preflight["is_safe_to_send"] is True
    assert preflight["failure_reasons"] == []

    checklist = client.get(
        f"/api/operations/campaigns/{campaign_id}/launch-checklist",
        headers=headers,
    ).json()
    dns_item = next(item for item in checklist["items"] if item["key"] == "dns_preflight")
    assert dns_item["passed"] is True


@patch("cockpit.api.operations.DeliverabilityPreflight.verify_domain", new_callable=AsyncMock)
def test_campaign_preflight_endpoint_is_tenant_isolated(mock_verify, tmp_path):
    from cockpit.services.preflight import PreflightResult

    mock_verify.return_value = PreflightResult(is_safe_to_send=True, failure_reasons=[])
    _app, client, _tenant_id, owner_headers = _auth_app(tmp_path)
    campaign_id = client.post(
        "/api/campaigns",
        headers=owner_headers,
        json={
            "customer_name": "Tenant Scoped",
            "offer": "Outcome engine",
            "icp_description": "B2B founders",
        },
    ).json()["id"]

    intruder = client.post(
        "/api/auth/signup",
        json={
            "email": "intruder@example.com",
            "password": "Password1!",
            "company_name": "Intruder Co",
        },
    )
    intruder_headers = {"Authorization": f"Bearer {intruder.json()['access_token']}"}

    response = client.post(
        f"/api/operations/campaigns/{campaign_id}/deliverability-preflight",
        headers=intruder_headers,
        json={"domain": "outbound.example"},
    )

    assert response.status_code == 404
    mock_verify.assert_not_awaited()


def test_paused_manual_campaign_can_activate_without_automatic_discovery(tmp_path):
    from cockpit.services.preflight import PreflightResult

    app, client, tenant_id, headers = _auth_app(tmp_path)
    _save_ready_mailbox(app, tenant_id)
    mailbox = client.get("/api/mailboxes", headers=headers).json()[0]
    assert mailbox["ready_for_campaign"]
    created = client.post("/api/campaigns", headers=headers, json={
        "customer_name": "Manual", "offer": "Demo", "icp_description": "Founders",
        "start_paused": True, "monthly_budget_cents": 2000, "reply_mode": "hitl",
        "message_mode": "template", "agent_type": "copilot", "auto_discover_people": False,
        "subject_template": "Demo", "body_template": "May I send the details you requested?",
    })
    assert created.status_code == 201 and created.json()["status"] == "paused"
    campaign_id = created.json()["id"]
    base = f"/api/operations/campaigns/{campaign_id}"
    result = client.post("/api/contacts/upload", params={"campaign_id": campaign_id}, headers=headers,
                         files={"file": ("contacts.csv", "email,name\ncustomer@example.test,Pat\n", "text/csv")})
    assert result.json()["loaded"] == 1
    with patch("cockpit.api.operations.DeliverabilityPreflight.verify_domain", new_callable=AsyncMock) as verify:
        verify.return_value = PreflightResult(is_safe_to_send=True, warnings=["Confirm the signing selector."])
        for domain, expected in [("other.example", 409), ("example.com", 200)]:
            preflight = client.post(base + "/deliverability-preflight", headers=headers, json={"domain": domain})
            assert preflight.json()["warnings"] == ["Confirm the signing selector."]
            assert client.post(base + "/activate", headers=headers, json={
                "permission_confirmed": True, "contact_count": 1,
                "audience_revision": app.state.store.audience_revision(campaign_id),
            }).status_code == expected

    assert app.state.store.get_engagement(campaign_id).status == "active"
    app.state.store.suppress_address(campaign_id, "customer@example.test")
    items = client.get(base + "/launch-checklist", headers=headers).json()["items"]
    assert not next(i for i in items if i["key"] == "contactable_prospects")["passed"]


def test_previous_onboarding_cannot_override_a_failed_dns_result():
    from cockpit.services.launch_checklist import PilotLaunchChecklist

    item = PilotLaunchChecklist._dns_item({
        "onboarding_status": "ACTIVE",
        "deliverability_preflight": {
            "domain": "example.test", "is_safe_to_send": False, "failure_reasons": ["SPF missing"],
        },
    })
    assert not item.passed and "SPF missing" in item.detail


def test_replacing_an_address_requires_rechecking_the_same_sized_list(tmp_path):
    from dataclasses import replace
    app, client, tenant_id, headers = _auth_app(tmp_path)
    cid = _save_campaign(app, tenant_id, ready=True)
    base = f"/api/operations/campaigns/{cid}"
    contact, = app.state.store.list_prospects(cid)
    check = client.get(base + "/launch-checklist", headers=headers).json()
    choice = {"permission_confirmed": True, "contact_count": 1,
              "audience_revision": check.get("audience_revision", "")}
    app.state.store.save_prospect(replace(contact, email="replacement@example.test"))
    result = client.post(base + "/activate", headers=headers, json=choice)
    assert result.status_code == 409
    assert not app.state.store.audience_confirmed(cid)
    assert app.state.store.get_engagement(cid).status == "paused"
    refreshed = client.get(base + "/launch-checklist", headers=headers).json()
    assert refreshed["audience_revision"] != choice["audience_revision"]
    choice["audience_revision"] = refreshed["audience_revision"]
    assert client.post(base + "/activate", headers=headers, json=choice).is_success
    assert app.state.store.audience_confirmed(cid)
