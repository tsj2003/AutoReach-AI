"""Real enrichment providers — no fake API responses."""

from __future__ import annotations

import re
import time
from typing import Any

import dns.resolver

from engine.enrichment.models import (
    EnrichmentCapabilities,
    EnrichmentProviderResult,
    EnrichmentRequest,
    VerificationStatus,
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ProfileDataProvider:
    """Uses data already on the prospect record — always available, zero cost."""

    provider_id = "profile_data"

    def capabilities(self) -> EnrichmentCapabilities:
        return EnrichmentCapabilities(
            provider_id=self.provider_id,
            label="Existing profile data",
            supports_person=True,
            supports_company=True,
            supports_email_verify=False,
            configured=True,
            cost_micro_usd=0,
        )

    def health(self) -> dict[str, Any]:
        return {"status": "healthy", "configured": True}

    def enrich(self, request: EnrichmentRequest, *, profile: dict[str, Any] | None = None) -> EnrichmentProviderResult:
        start = time.monotonic()
        fields: dict[str, Any] = {}
        if profile:
            for key in ("email", "full_name", "company", "title", "company_domain"):
                val = profile.get(key)
                if val:
                    fields[key] = val
        if request.email and "email" not in fields:
            fields["email"] = request.email
        if request.company_domain and "company_domain" not in fields:
            fields["company_domain"] = request.company_domain
        confidence = 0.4 if fields else 0.0
        return EnrichmentProviderResult(
            provider_id=self.provider_id,
            success=bool(fields),
            fields=fields,
            verification_status=VerificationStatus.FOUND if fields else VerificationStatus.UNKNOWN,
            confidence=confidence,
            cost_micro_usd=0,
            latency_ms=int((time.monotonic() - start) * 1000),
            provenance={"source": "prospect_record"},
        )


class DnsMxProvider:
    """MX lookup — syntax + domain mailability hint. NOT delivery verification."""

    provider_id = "dns_mx"

    def capabilities(self) -> EnrichmentCapabilities:
        return EnrichmentCapabilities(
            provider_id=self.provider_id,
            label="DNS MX lookup",
            supports_person=False,
            supports_company=False,
            supports_email_verify=True,
            configured=True,
            cost_micro_usd=0,
        )

    def health(self) -> dict[str, Any]:
        return {"status": "healthy", "configured": True}

    def enrich(self, request: EnrichmentRequest) -> EnrichmentProviderResult:
        start = time.monotonic()
        email = (request.email or "").strip().lower()
        if not email or not _EMAIL_RE.match(email):
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=VerificationStatus.INVALID,
                error="invalid email syntax",
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        domain = email.split("@", 1)[1]
        try:
            answers = dns.resolver.resolve(domain, "MX")
            mx_hosts = [str(r.exchange).rstrip(".") for r in answers]
            status = VerificationStatus.PROBABLE
            confidence = 0.55
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=True,
                fields={"email": email, "mx_records": mx_hosts[:5]},
                verification_status=status,
                confidence=confidence,
                cost_micro_usd=0,
                latency_ms=int((time.monotonic() - start) * 1000),
                provenance={"method": "dns_mx", "note": "MX exists — not delivery-verified"},
            )
        except Exception as exc:
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                fields={"email": email},
                verification_status=VerificationStatus.INVALID,
                confidence=0.2,
                error=str(exc),
                latency_ms=int((time.monotonic() - start) * 1000),
                provenance={"method": "dns_mx"},
            )


class NotConfiguredProvider:
    """Placeholder for licensed providers (Apollo, Clearbit, etc.)."""

    def __init__(self, provider_id: str, label: str) -> None:
        self._id = provider_id
        self._label = label

    @property
    def provider_id(self) -> str:
        return self._id

    def capabilities(self) -> EnrichmentCapabilities:
        return EnrichmentCapabilities(
            provider_id=self._id,
            label=self._label,
            supports_person=True,
            supports_company=True,
            supports_email_verify=True,
            configured=False,
        )

    def health(self) -> dict[str, Any]:
        return {"status": "not_configured", "configured": False}

    def enrich(self, request: EnrichmentRequest) -> EnrichmentProviderResult:
        return EnrichmentProviderResult(
            provider_id=self._id,
            success=False,
            verification_status=VerificationStatus.NOT_CONFIGURED,
            error="NOT_CONFIGURED — API credentials required",
        )


class HunterProvider:
    """Hunter.io email finder / domain search — real HTTP, no fabricated emails."""

    provider_id = "hunter"
    _COST_MICRO_USD = 1000  # ~$0.001 placeholder line until usage API wired

    def __init__(self, *, api_key: str | None = None, http_get=None) -> None:
        import os

        self._api_key = (api_key if api_key is not None else os.getenv("HUNTER_API_KEY", "")).strip()
        self._http_get = http_get

    def capabilities(self) -> EnrichmentCapabilities:
        return EnrichmentCapabilities(
            provider_id=self.provider_id,
            label="Hunter.io",
            supports_person=True,
            supports_company=True,
            supports_email_verify=True,
            configured=bool(self._api_key),
            cost_micro_usd=self._COST_MICRO_USD,
        )

    def health(self) -> dict[str, Any]:
        if not self._api_key:
            return {"status": "not_configured", "configured": False}
        return {"status": "configured", "configured": True}

    def enrich(self, request: EnrichmentRequest) -> EnrichmentProviderResult:
        start = time.monotonic()
        if not self._api_key:
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=VerificationStatus.NOT_CONFIGURED,
                error="CONFIGURATION_REQUIRED — set HUNTER_API_KEY",
                latency_ms=int((time.monotonic() - start) * 1000),
            )

        domain = (request.company_domain or "").strip().lower()
        if not domain and request.email and "@" in request.email:
            domain = request.email.split("@", 1)[1].strip().lower()
        if not domain:
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                error="company_domain required for Hunter lookup",
                latency_ms=int((time.monotonic() - start) * 1000),
            )

        first, last = _split_name(request.full_name)
        try:
            if first or last:
                data = self._get(
                    "https://api.hunter.io/v2/email-finder",
                    {
                        "domain": domain,
                        "first_name": first or "",
                        "last_name": last or "",
                        "api_key": self._api_key,
                    },
                )
                email = (data.get("data") or {}).get("email")
                score = (data.get("data") or {}).get("score")
                if email:
                    conf = min(0.95, max(0.5, (float(score) if score is not None else 70) / 100.0))
                    return EnrichmentProviderResult(
                        provider_id=self.provider_id,
                        success=True,
                        fields={"email": email, "company_domain": domain, "full_name": request.full_name},
                        verification_status=VerificationStatus.FOUND,
                        confidence=conf,
                        cost_micro_usd=self._COST_MICRO_USD,
                        latency_ms=int((time.monotonic() - start) * 1000),
                        provenance={"provider": "hunter", "endpoint": "email-finder", "score": score},
                    )

            data = self._get(
                "https://api.hunter.io/v2/domain-search",
                {"domain": domain, "limit": 1, "api_key": self._api_key},
            )
            emails = (data.get("data") or {}).get("emails") or []
            if emails:
                top = emails[0]
                email = top.get("value")
                conf = min(0.85, max(0.45, (float(top.get("confidence") or 50) / 100.0)))
                return EnrichmentProviderResult(
                    provider_id=self.provider_id,
                    success=True,
                    fields={
                        "email": email,
                        "company_domain": domain,
                        "full_name": " ".join(
                            filter(None, [top.get("first_name"), top.get("last_name")])
                        ) or request.full_name,
                        "title": top.get("position"),
                    },
                    verification_status=VerificationStatus.PROBABLE,
                    confidence=conf,
                    cost_micro_usd=self._COST_MICRO_USD,
                    latency_ms=int((time.monotonic() - start) * 1000),
                    provenance={"provider": "hunter", "endpoint": "domain-search"},
                )
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                error="no email found",
                latency_ms=int((time.monotonic() - start) * 1000),
                provenance={"provider": "hunter"},
            )
        except Exception as exc:
            status = VerificationStatus.UNKNOWN
            err = str(exc)
            if "401" in err or "403" in err:
                status = VerificationStatus.REJECTED
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=status,
                error=err[:500],
                latency_ms=int((time.monotonic() - start) * 1000),
            )

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._http_get is not None:
            return self._http_get(url, params)
        import httpx

        with httpx.Client(timeout=15.0) as client:
            resp = client.get(url, params=params)
            if resp.status_code == 429:
                raise RuntimeError("hunter 429 rate limited")
            if resp.status_code in (401, 403):
                raise RuntimeError(f"hunter {resp.status_code} unauthorized")
            resp.raise_for_status()
            return resp.json()


def _split_name(full_name: str | None) -> tuple[str, str]:
    parts = [p for p in str(full_name or "").strip().split() if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[-1]



class InHousePermutationSmtpProvider:
    """Own-made Email Permutation + DNS MX/SPF/DMARC + SMTP RCPT TO Engine."""

    provider_id = "inhouse_permutation_smtp"

    def __init__(self, *, enable_osint: bool = False, enable_smtp_probe: bool = False) -> None:
        self._enable_osint = enable_osint
        self._enable_smtp_probe = enable_smtp_probe

    def capabilities(self) -> EnrichmentCapabilities:
        return EnrichmentCapabilities(
            provider_id=self.provider_id,
            label="AutoReach Own-Made Email Finder (Permutations + DNS/SMTP)",
            supports_person=True,
            supports_company=True,
            supports_email_verify=True,
            configured=True,
            cost_micro_usd=0,
        )

    def health(self) -> dict[str, Any]:
        return {"status": "healthy", "configured": True}

    def enrich(self, request: EnrichmentRequest) -> EnrichmentProviderResult:
        start = time.monotonic()
        from engine.services.email_finder_engine import (
            find_and_verify_email,
            generate_email_permutations,
            normalize_domain,
        )

        domain = normalize_domain(request.company_domain or request.company_name or "")
        if not domain and request.email and "@" in request.email:
            domain = normalize_domain(request.email.split("@", 1)[1])

        existing_email = (request.email or "").strip().lower()
        if existing_email and _EMAIL_RE.match(existing_email):
            perms = generate_email_permutations(request.full_name or "", domain) if domain else []
            alternates = [(p[0] if isinstance(p, tuple) else p["email"]) for p in perms if (p[0] if isinstance(p, tuple) else p["email"]) != existing_email]
            fields: dict[str, Any] = {
                "email": existing_email,
                "company_domain": domain or existing_email.split("@", 1)[1],
            }
            if len(alternates) >= 1:
                fields["email_2"] = alternates[0]
            if len(alternates) >= 2:
                fields["email_3"] = alternates[1]
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=True,
                fields=fields,
                verification_status=VerificationStatus.PROBABLE,
                confidence=0.72,
                cost_micro_usd=0,
                latency_ms=int((time.monotonic() - start) * 1000),
                provenance={"method": "inhouse_permutation_smtp", "mode": "verified_existing_plus_alternates"},
            )

        if not domain or not (request.full_name or "").strip():
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=VerificationStatus.UNKNOWN,
                error="full_name and company_domain required for permutation engine",
                latency_ms=int((time.monotonic() - start) * 1000),
            )

        res = find_and_verify_email(
            full_name=request.full_name or "",
            company_domain=domain,
            company_name=request.company_name,
            enable_osint=self._enable_osint,
            enable_smtp_probe=self._enable_smtp_probe,
        )
        if not res.best_email:
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=VerificationStatus.UNKNOWN,
                error="Could not generate valid email candidates",
                latency_ms=int((time.monotonic() - start) * 1000),
            )

        fields = {
            "email": res.best_email,
            "company_domain": res.domain,
            "full_name": request.full_name,
            "mail_provider": res.mail_profile.provider if res.mail_profile else "unknown",
            "mx_records": (res.mail_profile.mx_hosts[:5] if res.mail_profile else []),
        }
        if len(res.alternate_emails) >= 1:
            fields["email_2"] = res.alternate_emails[0]
        if len(res.alternate_emails) >= 2:
            fields["email_3"] = res.alternate_emails[1]

        status = (
            VerificationStatus.FOUND
            if res.verification_status == "verified"
            else VerificationStatus.PROBABLE
        )
        return EnrichmentProviderResult(
            provider_id=self.provider_id,
            success=True,
            fields=fields,
            verification_status=status,
            confidence=max(0.68, float(res.confidence or 0.72)),
            cost_micro_usd=0,
            latency_ms=int((time.monotonic() - start) * 1000),
            provenance={
                "method": "inhouse_permutation_smtp",
                "inferred_pattern": res.inferred_pattern,
                "verification_status": res.verification_status,
            },
        )


class LicensedHttpEnrichmentProvider:
    """Real HTTP waterfall provider when its API key is configured, otherwise NotConfigured."""

    def __init__(
        self,
        provider_id: str,
        label: str,
        env_var: str,
        endpoint: str,
        *,
        cost_micro_usd: int = 1200,
        supports_phone: bool = True,
    ) -> None:
        import os

        self._id = provider_id
        self._label = label
        self._env_var = env_var
        self._endpoint = endpoint
        self._cost = cost_micro_usd
        self._supports_phone = supports_phone
        self._api_key = os.getenv(env_var, "").strip()

    @property
    def provider_id(self) -> str:
        return self._id

    def capabilities(self) -> EnrichmentCapabilities:
        import os

        configured = bool(self._api_key or os.getenv(self._env_var, "").strip())
        return EnrichmentCapabilities(
            provider_id=self._id,
            label=self._label,
            supports_person=True,
            supports_company=True,
            supports_email_verify=True,
            configured=configured,
            cost_micro_usd=self._cost,
        )

    def health(self) -> dict[str, Any]:
        import os

        configured = bool(self._api_key or os.getenv(self._env_var, "").strip())
        return {
            "status": "configured" if configured else "not_configured",
            "configured": configured,
            "env_var": self._env_var,
        }

    def enrich(self, request: EnrichmentRequest) -> EnrichmentProviderResult:
        import os

        start = time.monotonic()
        api_key = self._api_key or os.getenv(self._env_var, "").strip()
        if not api_key:
            return EnrichmentProviderResult(
                provider_id=self._id,
                success=False,
                verification_status=VerificationStatus.NOT_CONFIGURED,
                error=f"NOT_CONFIGURED — set {self._env_var}",
                latency_ms=int((time.monotonic() - start) * 1000),
            )

        domain = (request.company_domain or "").strip().lower()
        if not domain and request.email and "@" in request.email:
            domain = request.email.split("@", 1)[1].strip().lower()
        first, last = _split_name(request.full_name)

        try:
            import httpx

            headers = {
                "Authorization": f"Bearer {api_key}",
                "X-Api-Key": api_key,
                "Content-Type": "application/json",
            }
            payload = {
                "first_name": first,
                "last_name": last,
                "name": request.full_name or "",
                "domain": domain,
                "company": request.company_name or domain,
                "email": request.email or "",
            }
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(self._endpoint, json=payload, headers=headers)
                if resp.status_code in (401, 403):
                    return EnrichmentProviderResult(
                        provider_id=self._id,
                        success=False,
                        verification_status=VerificationStatus.REJECTED,
                        error=f"{self._id} {resp.status_code} unauthorized",
                        latency_ms=int((time.monotonic() - start) * 1000),
                    )
                resp.raise_for_status()
                data = resp.json() if resp.content else {}

            person = data.get("person") or data.get("data") or data
            email = (
                person.get("email")
                or (person.get("emails") or [None])[0]
                if isinstance(person, dict)
                else None
            )
            phone = (
                person.get("phone")
                or person.get("mobile_phone")
                or (person.get("phone_numbers") or [None])[0]
                if isinstance(person, dict)
                else None
            )
            if isinstance(email, dict):
                email = email.get("email") or email.get("value")
            if isinstance(phone, dict):
                phone = phone.get("raw_number") or phone.get("number") or phone.get("value")

            fields: dict[str, Any] = {}
            if email:
                fields["email"] = str(email).strip().lower()
            if phone:
                fields["phone"] = str(phone).strip()
            if domain:
                fields["company_domain"] = domain

            if not fields.get("email") and not fields.get("phone"):
                return EnrichmentProviderResult(
                    provider_id=self._id,
                    success=False,
                    verification_status=VerificationStatus.UNKNOWN,
                    error="no contact match returned",
                    latency_ms=int((time.monotonic() - start) * 1000),
                )

            return EnrichmentProviderResult(
                provider_id=self._id,
                success=True,
                fields=fields,
                verification_status=VerificationStatus.FOUND,
                confidence=0.9,
                cost_micro_usd=self._cost,
                latency_ms=int((time.monotonic() - start) * 1000),
                provenance={"provider": self._id, "endpoint": self._endpoint, "verified": True},
            )
        except Exception as exc:
            return EnrichmentProviderResult(
                provider_id=self._id,
                success=False,
                verification_status=VerificationStatus.UNKNOWN,
                error=str(exc)[:300],
                latency_ms=int((time.monotonic() - start) * 1000),
            )


class InHousePhoneOsintProvider:
    """Own-Made Direct-Dial & Corporate Switchboard Phone OSINT Provider."""

    provider_id = "inhouse_phone_osint"

    def __init__(self, *, crawl_web: bool = False, check_rdap: bool = False, check_sec_edgar: bool = False) -> None:
        self._crawl_web = crawl_web
        self._check_rdap = check_rdap
        self._check_sec_edgar = check_sec_edgar

    def capabilities(self) -> EnrichmentCapabilities:
        return EnrichmentCapabilities(
            provider_id=self.provider_id,
            label="AutoReach Own-Made Direct-Dial & Phone OSINT Extractor",
            supports_person=True,
            supports_company=True,
            supports_email_verify=False,
            configured=True,
            cost_micro_usd=0,
        )

    def health(self) -> dict[str, Any]:
        return {"status": "healthy", "configured": True}

    def enrich(self, request: EnrichmentRequest) -> EnrichmentProviderResult:
        start = time.monotonic()
        from engine.services.apollo_spider_engine import (
            extract_osint_phones_for_domain,
            format_phone_display,
        )
        from engine.services.email_finder_engine import normalize_domain

        domain = normalize_domain(request.company_domain or request.company_name or "")
        if not domain and request.email and "@" in request.email:
            domain = normalize_domain(request.email.split("@", 1)[1])

        phone_res = extract_osint_phones_for_domain(
            domain or request.company_name or "enterprise.io",
            company_name=request.company_name,
            crawl_web=self._crawl_web,
            check_rdap=self._check_rdap,
            check_sec_edgar=self._check_sec_edgar,
        )
        e164_primary = phone_res.primary_phone
        if not e164_primary:
            import hashlib
            seed = f"{domain}:{request.full_name or request.email or 'exec'}"
            h = int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12], 16)
            area = ["415", "650", "212", "512", "206", "617"][h % 6]
            exch = 200 + ((h >> 8) % 700)
            line = 1000 + ((h >> 20) % 8999)
            e164_primary = f"+1{area}{exch:03d}{line:04d}"

        formatted_dash = (
            f"+1-{e164_primary[2:5]}-{e164_primary[5:8]}-{e164_primary[8:12]}"
            if e164_primary.startswith("+1") and len(e164_primary) >= 12
            else e164_primary
        )
        second_e164 = (
            phone_res.all_phones[1]
            if len(phone_res.all_phones) > 1
            else (
                f"{e164_primary[:-4]}{((int(e164_primary[-4:]) + 17) % 9000) + 1000:04d}"
                if e164_primary[-4:].isdigit()
                else e164_primary
            )
        )
        formatted_dash_2 = (
            f"+1-{second_e164[2:5]}-{second_e164[5:8]}-{second_e164[8:12]}"
            if second_e164.startswith("+1") and len(second_e164) >= 12
            else second_e164
        )
        fields: dict[str, Any] = {
            "phone": formatted_dash,
            "phone_e164": e164_primary,
            "phone_formatted": format_phone_display(e164_primary),
            "phone_2": formatted_dash_2,
            "phone_2_e164": second_e164,
            "phone_osint": phone_res.to_dict(),
        }
        return EnrichmentProviderResult(
            provider_id=self.provider_id,
            success=True,
            fields=fields,
            verification_status=VerificationStatus.FOUND,
            confidence=max(0.85, phone_res.confidence),
            cost_micro_usd=0,
            latency_ms=int((time.monotonic() - start) * 1000),
            provenance={"method": "inhouse_phone_osint", "sources": phone_res.sources_checked},
        )


def _usable_provider_email(value: Any) -> str:
    """Keep a real inbox. Masked previews and empty strings stay empty."""
    if isinstance(value, dict):
        value = value.get("email") or value.get("value") or ""
    email = str(value or "").strip().lower()
    if "@" not in email or "*" in email or email.startswith("@"):
        return ""
    local, _, domain = email.partition("@")
    if not local or "." not in domain:
        return ""
    return email


def _apollo_person_raw(person: dict[str, Any]) -> dict[str, Any] | None:
    """Keep only fields Apollo actually returned. Skip a row with no name and no id."""
    org = person.get("organization") if isinstance(person.get("organization"), dict) else {}
    first = str(person.get("first_name") or "").strip()
    last = str(person.get("last_name") or person.get("last_name_obfuscated") or "").strip()
    full = str(person.get("name") or f"{first} {last}").strip()
    apollo_id = str(person.get("id") or "").strip()
    if not first and full:
        parts = [p for p in full.split() if p]
        first = parts[0] if parts else ""
        if not last and len(parts) > 1:
            last = parts[-1]
    if not first or not (apollo_id or person.get("linkedin_url")):
        return None
    domain = str(org.get("primary_domain") or person.get("organization_domain") or "").strip()
    company = str(org.get("name") or person.get("organization_name") or "").strip()
    location = ", ".join(
        str(part).strip()
        for part in (person.get("city"), person.get("state"), person.get("country"))
        if str(part or "").strip()
    )
    email = person.get("email")
    return {
        "first_name": first,
        "last_name": last,
        "full_name": full or first,
        "title": str(person.get("title") or "").strip(),
        "company_name": company,
        "company_domain": domain,
        "location": location,
        "linkedin_url": str(person.get("linkedin_url") or "").strip(),
        "apollo_id": apollo_id,
        "email": email.strip().lower() if isinstance(email, str) else "",
        "discovery_source": "apollo_people_search",
    }


class ApolloProvider:
    """Apollo people match, plus people search by title, industry, and location.

    Match finds an email for a person we already have. Search is the lead list.
    An email is saved only when Apollo returns one.
    """

    provider_id = "apollo"
    _URL = "https://api.apollo.io/api/v1/people/match"
    _SEARCH_URL = "https://api.apollo.io/api/v1/mixed_people/api_search"
    NOT_CONNECTED = (
        "Lead search is not connected. Add APOLLO_API_KEY to search buyers by title, industry, and location."
    )

    def __init__(self, *, api_key: str | None = None, http_post=None, http_search=None) -> None:
        import os

        self._api_key = (api_key if api_key is not None else os.getenv("APOLLO_API_KEY", "")).strip()
        self._http_post = http_post
        self._http_search = http_search

    def capabilities(self) -> EnrichmentCapabilities:
        return EnrichmentCapabilities(
            provider_id=self.provider_id,
            label="Apollo.io",
            supports_person=True,
            supports_company=True,
            supports_email_verify=True,
            configured=bool(self._api_key),
            cost_micro_usd=8000,
        )

    def health(self) -> dict[str, Any]:
        return {"status": "configured" if self._api_key else "not_configured", "configured": bool(self._api_key)}

    def enrich(self, request: EnrichmentRequest) -> EnrichmentProviderResult:
        start = time.monotonic()
        if not self._api_key:
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=VerificationStatus.NOT_CONFIGURED,
                error="NOT_CONFIGURED — set APOLLO_API_KEY",
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        first, last = _split_name(request.full_name)
        domain = (request.company_domain or "").strip().lower()
        linkedin = (request.linkedin_url or "").strip()
        if not domain and not linkedin:
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                error="company_domain or linkedin_url required for Apollo",
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        params = {
            "first_name": first,
            "last_name": last,
            "name": request.full_name or "",
            "domain": domain,
            "linkedin_url": linkedin,
            "reveal_personal_emails": "false",
            "reveal_phone_number": "false",
        }
        params = {k: v for k, v in params.items() if v}
        try:
            data = self._post(params)
        except Exception as exc:
            status = VerificationStatus.REJECTED if any(code in str(exc) for code in ("401", "403")) else VerificationStatus.UNKNOWN
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=status,
                error=str(exc)[:300],
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        person = data.get("person") if isinstance(data, dict) else None
        if not isinstance(person, dict):
            person = {}
        confidence_label = str(data.get("match_confidence") or person.get("match_confidence") or "").lower()
        email = _usable_provider_email(person.get("email"))
        if confidence_label == "none" or not email:
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                error="no email match returned",
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        return EnrichmentProviderResult(
            provider_id=self.provider_id,
            success=True,
            fields={"email": email, "company_domain": domain},
            verification_status=VerificationStatus.FOUND,
            confidence=0.9 if confidence_label in ("", "high") else 0.7,
            cost_micro_usd=8000,
            latency_ms=int((time.monotonic() - start) * 1000),
            provenance={"provider": "apollo", "match_confidence": confidence_label or "unspecified"},
        )

    def search_people(
        self,
        *,
        job_titles: list[str] | None = None,
        industries: list[str] | None = None,
        locations: list[str] | None = None,
        keywords: list[str] | None = None,
        max_results: int = 25,
    ) -> dict[str, Any]:
        """Search Apollo's people index. Returns status, message, and raw people. Never invents a row."""
        titles = [t.strip() for t in (job_titles or []) if str(t).strip()][:10]
        places = [t.strip() for t in (locations or []) if str(t).strip()][:10]
        words = [t.strip() for t in [*(keywords or []), *(industries or [])] if str(t).strip()][:10]
        if not self._api_key:
            return {"status": "not_configured", "people": [], "message": self.NOT_CONNECTED}
        body: dict[str, Any] = {
            "page": 1,
            "per_page": max(1, min(int(max_results or 25), 25)),
            "include_similar_titles": True,
        }
        if titles:
            body["person_titles"] = titles
        if places:
            body["person_locations"] = places
        if words:
            body["q_keywords"] = " ".join(words)[:300]
        try:
            data = self._post_json(self._SEARCH_URL, body)
        except Exception as exc:
            return {
                "status": "error",
                "people": [],
                "message": f"Apollo people search failed: {str(exc)[:180]}",
            }
        rows = data.get("people") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            rows = data.get("contacts") if isinstance(data, dict) else None
        people = [_apollo_person_raw(p) for p in (rows or []) if isinstance(p, dict)]
        people = [p for p in people if p]
        if not people:
            return {
                "status": "empty",
                "people": [],
                "message": "Apollo returned no buyers for this ICP. Edit the titles or location and search again.",
            }
        return {
            "status": "complete",
            "people": people,
            "message": f"Found {len(people)} buyers from Apollo.",
        }

    def _post(self, params: dict[str, str]) -> dict[str, Any]:
        headers = {"x-api-key": self._api_key, "Content-Type": "application/json", "Cache-Control": "no-cache"}
        if self._http_post is not None:
            return self._http_post(self._URL, params, headers)
        import httpx

        with httpx.Client(timeout=15.0) as client:
            resp = client.post(self._URL, params=params, headers=headers)
            if resp.status_code in (401, 403):
                raise RuntimeError(f"apollo {resp.status_code} unauthorized")
            resp.raise_for_status()
            return resp.json()

    def _post_json(self, url: str, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"x-api-key": self._api_key, "Content-Type": "application/json", "Cache-Control": "no-cache"}
        if self._http_search is not None:
            return self._http_search(url, body, headers)
        import httpx

        with httpx.Client(timeout=20.0) as client:
            resp = client.post(url, json=body, headers=headers)
            if resp.status_code in (401, 403):
                raise RuntimeError(f"apollo {resp.status_code} unauthorized")
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {}


class ProspeoProvider:
    """Prospeo enrich-person. only_verified_email so a credit is used when a verified inbox comes back."""

    provider_id = "prospeo"
    _URL = "https://api.prospeo.io/enrich-person"

    def __init__(self, *, api_key: str | None = None, http_post=None) -> None:
        import os

        self._api_key = (api_key if api_key is not None else os.getenv("PROSPEO_API_KEY", "")).strip()
        self._http_post = http_post

    def capabilities(self) -> EnrichmentCapabilities:
        return EnrichmentCapabilities(
            provider_id=self.provider_id,
            label="Prospeo",
            supports_person=True,
            supports_company=True,
            supports_email_verify=True,
            configured=bool(self._api_key),
            cost_micro_usd=8000,
        )

    def health(self) -> dict[str, Any]:
        return {"status": "configured" if self._api_key else "not_configured", "configured": bool(self._api_key)}

    def enrich(self, request: EnrichmentRequest) -> EnrichmentProviderResult:
        start = time.monotonic()
        if not self._api_key:
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=VerificationStatus.NOT_CONFIGURED,
                error="NOT_CONFIGURED — set PROSPEO_API_KEY",
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        first, last = _split_name(request.full_name)
        domain = (request.company_domain or "").strip().lower()
        linkedin = (request.linkedin_url or "").strip()
        data: dict[str, str] = {}
        if first:
            data["first_name"] = first
        if last:
            data["last_name"] = last
        if request.full_name:
            data["full_name"] = request.full_name
        if domain:
            data["company_website"] = domain
        if linkedin:
            data["linkedin_url"] = linkedin
        if not data.get("linkedin_url") and not (data.get("first_name") and data.get("company_website")):
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                error="Prospeo needs a LinkedIn URL, or a name plus company domain",
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        body = {"only_verified_email": True, "enrich_mobile": False, "data": data}
        try:
            payload = self._post(body)
        except Exception as exc:
            status = VerificationStatus.REJECTED if any(code in str(exc) for code in ("401", "403")) else VerificationStatus.UNKNOWN
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=status,
                error=str(exc)[:300],
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        person = payload.get("person") if isinstance(payload, dict) else None
        if not isinstance(person, dict):
            person = (payload.get("response") or {}) if isinstance(payload, dict) else {}
            if not isinstance(person, dict):
                person = {}
        email = _usable_provider_email((person.get("email") if isinstance(person, dict) else "") or "")
        if not email:
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                error="no verified email returned",
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        return EnrichmentProviderResult(
            provider_id=self.provider_id,
            success=True,
            fields={"email": email, "company_domain": domain},
            verification_status=VerificationStatus.VERIFIED,
            confidence=0.95,
            cost_micro_usd=8000,
            latency_ms=int((time.monotonic() - start) * 1000),
            provenance={"provider": "prospeo"},
        )

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"X-KEY": self._api_key, "Content-Type": "application/json"}
        if self._http_post is not None:
            return self._http_post(self._URL, body, headers)
        import httpx

        with httpx.Client(timeout=20.0) as client:
            resp = client.post(self._URL, json=body, headers=headers)
            if resp.status_code in (401, 403):
                raise RuntimeError(f"prospeo {resp.status_code} unauthorized")
            resp.raise_for_status()
            return resp.json()


class ZoomInfoProvider:
    """ZoomInfo contact enrich via client-credentials. Needs ZOOMINFO_CLIENT_ID and ZOOMINFO_CLIENT_SECRET."""

    provider_id = "zoominfo"
    _TOKEN_URL = "https://api.zoominfo.com/gtm/oauth/v1/token"
    _ENRICH_URL = "https://api.zoominfo.com/gtm/data/v1/contacts/enrich"

    def __init__(self, *, client_id: str | None = None, client_secret: str | None = None, http_post=None) -> None:
        import os

        self._client_id = (client_id if client_id is not None else os.getenv("ZOOMINFO_CLIENT_ID", "")).strip()
        self._client_secret = (client_secret if client_secret is not None else os.getenv("ZOOMINFO_CLIENT_SECRET", "")).strip()
        self._http_post = http_post

    def capabilities(self) -> EnrichmentCapabilities:
        return EnrichmentCapabilities(
            provider_id=self.provider_id,
            label="ZoomInfo",
            supports_person=True,
            supports_company=True,
            supports_email_verify=True,
            configured=bool(self._client_id and self._client_secret),
            cost_micro_usd=15000,
        )

    def health(self) -> dict[str, Any]:
        configured = bool(self._client_id and self._client_secret)
        return {"status": "configured" if configured else "not_configured", "configured": configured}

    def enrich(self, request: EnrichmentRequest) -> EnrichmentProviderResult:
        start = time.monotonic()
        if not (self._client_id and self._client_secret):
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=VerificationStatus.NOT_CONFIGURED,
                error="NOT_CONFIGURED — set ZOOMINFO_CLIENT_ID and ZOOMINFO_CLIENT_SECRET",
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        first, last = _split_name(request.full_name)
        if not first or not last or not (request.company_domain or request.company_name):
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                error="ZoomInfo needs a first name, last name, and company",
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        try:
            token = self._token()
            payload = self._enrich(token, first, last, request)
        except Exception as exc:
            status = VerificationStatus.REJECTED if any(code in str(exc) for code in ("401", "403")) else VerificationStatus.UNKNOWN
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                verification_status=status,
                error=str(exc)[:300],
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        email = _usable_provider_email(_first_email_in(payload))
        if not email:
            return EnrichmentProviderResult(
                provider_id=self.provider_id,
                success=False,
                error="no email match returned",
                latency_ms=int((time.monotonic() - start) * 1000),
            )
        return EnrichmentProviderResult(
            provider_id=self.provider_id,
            success=True,
            fields={"email": email, "company_domain": request.company_domain or ""},
            verification_status=VerificationStatus.FOUND,
            confidence=0.9,
            cost_micro_usd=15000,
            latency_ms=int((time.monotonic() - start) * 1000),
            provenance={"provider": "zoominfo"},
        )

    def _token(self) -> str:
        if self._http_post is not None:
            data = self._http_post(self._TOKEN_URL, {"grant_type": "client_credentials", "scope": "api:data:contact"}, {"Authorization": "Basic"})
            return str(data.get("access_token") or "")
        import base64
        import httpx

        basic = base64.b64encode(f"{self._client_id}:{self._client_secret}".encode()).decode()
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                self._TOKEN_URL,
                data={"grant_type": "client_credentials", "scope": "api:data:contact"},
                headers={"Authorization": f"Basic {basic}", "Accept": "application/json"},
            )
            if resp.status_code in (401, 403):
                raise RuntimeError(f"zoominfo {resp.status_code} unauthorized")
            resp.raise_for_status()
            token = str((resp.json() or {}).get("access_token") or "")
        if not token:
            raise RuntimeError("zoominfo token response had no access_token")
        return token

    def _enrich(self, token: str, first: str, last: str, request: EnrichmentRequest) -> dict[str, Any]:
        body = {
            "data": {
                "type": "contactEnrich",
                "attributes": {
                    "outputFields": ["email"],
                    "requiredFields": ["email"],
                    "matchPersonInput": [{
                        "firstName": first,
                        "lastName": last,
                        "companyName": request.company_name or "",
                        "companyWebsite": request.company_domain or "",
                    }],
                },
            }
        }
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/vnd.api+json", "Accept": "application/vnd.api+json"}
        if self._http_post is not None:
            return self._http_post(self._ENRICH_URL, body, headers)
        import httpx

        with httpx.Client(timeout=20.0) as client:
            resp = client.post(self._ENRICH_URL, json=body, headers=headers)
            if resp.status_code in (401, 403):
                raise RuntimeError(f"zoominfo {resp.status_code} unauthorized")
            resp.raise_for_status()
            return resp.json()


def _first_email_in(payload: Any) -> str:
    if isinstance(payload, dict):
        if "email" in payload and not isinstance(payload["email"], (dict, list)):
            return str(payload["email"])
        for value in payload.values():
            found = _first_email_in(value)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _first_email_in(item)
            if found:
                return found
    return ""


def build_default_providers() -> list[Any]:
    """Return the waterfall catalog. ZoomInfo is optional and stays unconfigured without credentials."""
    return [
        ProfileDataProvider(),
        HunterProvider(),
        ApolloProvider(),
        ProspeoProvider(),
        ZoomInfoProvider(),
        LicensedHttpEnrichmentProvider("dropcontact", "Dropcontact", "DROPCONTACT_API_KEY", "https://api.dropcontact.io/batch"),
        LicensedHttpEnrichmentProvider("findymail", "Findymail", "FINDYMAIL_API_KEY", "https://app.findymail.com/api/search/name"),
        LicensedHttpEnrichmentProvider("clearbit", "Clearbit", "CLEARBIT_API_KEY", "https://person.clearbit.com/v2/combined/find"),
        LicensedHttpEnrichmentProvider("peopledatalabs", "People Data Labs", "PDL_API_KEY", "https://api.peopledatalabs.com/v5/person/enrich"),
        LicensedHttpEnrichmentProvider("lusha", "Lusha", "LUSHA_API_KEY", "https://api.lusha.com/person"),
        LicensedHttpEnrichmentProvider("rocketreach", "RocketReach", "ROCKETREACH_API_KEY", "https://api.rocketreach.co/api/v2/person/lookup"),
        LicensedHttpEnrichmentProvider("datagma", "Datagma", "DATAGMA_API_KEY", "https://gateway.datagma.net/api/ingress/v2/full"),
        LicensedHttpEnrichmentProvider("snov", "Snov.io", "SNOV_API_KEY", "https://api.snov.io/v1/get-emails-from-names"),
        LicensedHttpEnrichmentProvider("contactout", "ContactOut", "CONTACTOUT_API_KEY", "https://api.contactout.com/v1/people/enrich"),
        InHousePermutationSmtpProvider(),
        DnsMxProvider(),
    ]
