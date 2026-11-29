"""Hunter, Apollo, Prospeo, and ZoomInfo return an email only when their API does."""

from engine.enrichment.models import EnrichmentRequest, VerificationStatus
from engine.enrichment.providers import ApolloProvider, ProspeoProvider, ZoomInfoProvider
from engine.services.people_discovery import DiscoveredBuyer, _fill_emails_from_licensed_providers


def _request() -> EnrichmentRequest:
    return EnrichmentRequest(
        tenant_id="t1",
        prospect_id="p1",
        full_name="Ada Lovelace",
        company_domain="acme.com",
        company_name="Acme",
        linkedin_url="https://www.linkedin.com/in/ada-lovelace",
        required_fields=["email"],
    )


def test_apollo_saves_returned_email_and_rejects_a_masked_one():
    def post(url, params, headers):
        assert "people/match" in url
        assert params["domain"] == "acme.com"
        assert headers["x-api-key"] == "apollo-key"
        return {"match_confidence": "high", "person": {"email": "ada@acme.com"}}

    result = ApolloProvider(api_key="apollo-key", http_post=post).enrich(_request())
    assert result.success is True
    assert result.fields["email"] == "ada@acme.com"

    masked = ApolloProvider(
        api_key="apollo-key",
        http_post=lambda url, params, headers: {"person": {"email": "ada*****@acme.com"}},
    ).enrich(_request())
    assert masked.success is False


def test_apollo_without_key_is_not_configured():
    result = ApolloProvider(api_key="").enrich(_request())
    assert result.verification_status == VerificationStatus.NOT_CONFIGURED


def test_prospeo_saves_a_verified_email():
    def post(url, body, headers):
        assert url.endswith("/enrich-person")
        assert body["only_verified_email"] is True
        assert body["data"]["linkedin_url"].endswith("/ada-lovelace")
        assert headers["X-KEY"] == "prospeo-key"
        return {"person": {"email": {"status": "VERIFIED", "revealed": True, "email": "ada@acme.com"}}}

    result = ProspeoProvider(api_key="prospeo-key", http_post=post).enrich(_request())
    assert result.success is True
    assert result.fields["email"] == "ada@acme.com"
    assert result.verification_status == VerificationStatus.VERIFIED


def test_zoominfo_uses_client_credentials_then_enrich():
    calls = []

    def post(url, body, headers):
        calls.append(url)
        if url.endswith("/token"):
            return {"access_token": "zi-token"}
        assert headers["Authorization"] == "Bearer zi-token"
        return {"data": [{"attributes": {"email": "ada@acme.com"}}]}

    result = ZoomInfoProvider(client_id="id", client_secret="secret", http_post=post).enrich(_request())
    assert result.success is True
    assert result.fields["email"] == "ada@acme.com"
    assert any(url.endswith("/token") for url in calls)
    assert any(url.endswith("/enrich") for url in calls)


def test_zoominfo_without_secret_is_not_configured():
    result = ZoomInfoProvider(client_id="id", client_secret="").enrich(_request())
    assert result.verification_status == VerificationStatus.NOT_CONFIGURED


def test_discovery_fill_skips_when_no_provider_is_configured(monkeypatch):
    monkeypatch.delenv("HUNTER_API_KEY", raising=False)
    monkeypatch.delenv("APOLLO_API_KEY", raising=False)
    monkeypatch.delenv("PROSPEO_API_KEY", raising=False)
    monkeypatch.delenv("ZOOMINFO_CLIENT_ID", raising=False)
    monkeypatch.delenv("ZOOMINFO_CLIENT_SECRET", raising=False)
    buyer = DiscoveredBuyer(
        first_name="Ada",
        last_name="Lovelace",
        full_name="Ada Lovelace",
        company_domain="acme.com",
        linkedin_url="https://www.linkedin.com/in/ada-lovelace",
    )
    assert _fill_emails_from_licensed_providers([buyer]) == 0
    assert buyer.email == ""
