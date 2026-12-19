"""DKIM is surfaced as a non-blocking warning (selector-specific → can't hard-fail)."""

from __future__ import annotations

import base64

import pytest

from cockpit.services.preflight import DeliverabilityPreflight


class _FakePreflight(DeliverabilityPreflight):
    def __init__(self, txt_by_name):
        self._txt = txt_by_name

    async def _lookup_txt(self, qname):
        return self._txt.get(qname, [])


@pytest.mark.asyncio
async def test_dkim_missing_is_a_warning_not_a_block():
    pf = _FakePreflight({
        "acme.com": ["v=spf1 include:_spf.google.com ~all"],
        "_dmarc.acme.com": ["v=DMARC1; p=quarantine"],
        # no *_domainkey records → DKIM undetected
    })
    result = await pf.verify_domain("acme.com")
    assert result.is_safe_to_send is True          # SPF + DMARC present → not blocked
    assert result.failure_reasons == []
    assert any("DKIM" in w for w in result.warnings)  # but flagged


@pytest.mark.asyncio
async def test_dkim_present_produces_no_warning():
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    key = base64.b64encode(public.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)).decode()
    pf = _FakePreflight({
        "acme.com": ["v=spf1 include:_spf.google.com ~all"],
        "_dmarc.acme.com": ["v=DMARC1; p=reject"],
        "google._domainkey.acme.com": [f"v=DKIM1; k=rsa; p={key}"],
    })
    result = await pf.verify_domain("acme.com")
    assert result.is_safe_to_send is True
    assert result.warnings == []


@pytest.mark.asyncio
@pytest.mark.parametrize("record", [
    "v=DKIM1; k=rsa; p=", "v=DKIM1; p=not-a-key",
    "v=DKIM1; k=rsa", "v=DKIM1; k=ed25519; p=AA==", "redirect=www.example.com/p=abc",
])
async def test_revoked_or_invalid_dkim_is_never_a_detected_key(record):
    pf = _FakePreflight({
        "acme.com": ["v=spf1 include:_spf.google.com ~all"],
        "_dmarc.acme.com": ["v=DMARC1; p=none"],
        "google._domainkey.acme.com": [record],
    })
    result = await pf.verify_domain("ACME.COM.")
    assert result.is_safe_to_send and not result.failure_reasons
    assert "No usable DKIM" in result.warnings[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(("records", "reason"), [
    ({"acme.com": ["v=spf1 include:a.test -all", "v=spf1 include:b.test -all"]}, "Multiple SPF"),
    ({"acme.com": ["prefix v=spf1 include:a.test ~all", "v=spf10 -all"]}, "SPF missing"),
    ({"acme.com": ["v=spf1 +all"]}, "SPF authorizes every sender"),
    ({"acme.com": ["v=spf1 -all"]}, "SPF does not authorize"),
    ({"_dmarc.acme.com": ["v=DMARC1; p=none", "v=DMARC1; p=reject"]}, "Multiple DMARC"),
    ({"_dmarc.acme.com": ["v=DMARC1; p=allow"]}, "explicit DMARC policy"),
    ({"_dmarc.acme.com": ["v=DMARC1; p=none; p=quarantine"]}, "explicit DMARC policy"),
    ({"_dmarc.acme.com": ["v=DMARC10; p=none"]}, "DMARC missing"),
])
async def test_ambiguous_or_unusable_policies_block_activation(records, reason):
    pf = _FakePreflight({
        "acme.com": ["v=spf1 include:_spf.google.com ~all"],
        "_dmarc.acme.com": ["v=DMARC1; p=reject"],
        **records,
    })
    result = await pf.verify_domain("acme.com")
    assert not result.is_safe_to_send
    assert reason in result.failure_reasons[0]


@pytest.mark.asyncio
async def test_resolver_failure_is_distinct_from_an_absent_record(monkeypatch):
    from dns.exception import Timeout
    from dns.resolver import NXDOMAIN

    async def resolve(name, kind):
        assert kind == "TXT"
        if name.startswith("_dmarc."):
            raise NXDOMAIN()
        raise Timeout()

    monkeypatch.setattr("cockpit.services.preflight.dns.asyncresolver.resolve", resolve)
    result = await DeliverabilityPreflight().verify_domain("acme.com")
    assert result.failure_reasons == ["SPF lookup failed. Retry when DNS is available.", "DMARC missing"]
    assert "DKIM lookup incomplete" in result.warnings[0]
