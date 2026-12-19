"""A real worker runtime with an isolated SQL database and a console adapter."""

import pytest

from engine import Engagement, EventKind, Job, JobKind, Prospect, open_storage
from engine.runtime.context import TenantContext
from engine.tasks import dispatch_email_send_task


@pytest.fixture
def tenant_context():
    return TenantContext(tenant_id="test", campaign_id="campaign", variables={}, encrypted_secrets={})


@pytest.mark.asyncio
async def test_dispatch_never_accepts_raw_mail_as_approval(tenant_context):
    result = await dispatch_email_send_task(
        payload={"to": "recipient@example.test", "body": "unsaved message"}, context=tenant_context,
    )
    assert not result.success
    assert result.error == "A stored, approved email job is required."


@pytest.mark.asyncio
async def test_dispatch_uses_stored_revision_and_cannot_replay_preview(tmp_path, monkeypatch, tenant_context):
    url = f"sqlite:///{tmp_path / 'worker.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("AUTOREACH_RUNTIME_SMART_DISPATCH", "0")
    monkeypatch.delenv("AUTOREACH_GMAIL_TOKEN_PATH", raising=False)
    store, events, _ = open_storage(url)
    store.save_engagement(Engagement(id="campaign", customer_name="Team", offer="Notes", icp_description="Customer"),
                          tenant_id="test")
    store.save_prospect(Prospect(id="p", engagement_id="campaign", email="reviewed@example.test"))
    job = Job(id="deliver", engagement_id="campaign", agent_id="a", prospect_id="p", kind=JobKind.EMAIL_SEND,
              state="awaiting_approval", requires_approval=True,
              payload={"subject": "Workshop", "body_text": "Here are the requested notes.",
                       "to_email": "reviewed@example.test"})
    store.save_job(job)

    async def run():
        return await dispatch_email_send_task(
            payload={"job_id": "deliver", "to_email": "ignored@example.test", "body_text": "ignored"},
            context=tenant_context,
        )

    assert not (await run()).success
    assert store.get_job(job.id).state == "awaiting_approval"
    job.state = "approved"
    job.payload["copilot_approved"] = True
    store.save_job(job)
    result = await run()
    assert not result.success and result.output["dry_run"] and not result.output["sent"]
    assert store.get_job(job.id).state == "succeeded"
    assert not (await run()).success
    preview, = events.list_recent(engagement_id="campaign", kind=EventKind.EMAIL_DRY_RUN.value)
    assert preview.payload["to"] == "reviewed@example.test"
    assert not list(events.list_recent(engagement_id="campaign", kind=EventKind.EMAIL_SENT.value))
