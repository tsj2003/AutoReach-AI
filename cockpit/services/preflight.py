"""Deliverability preflight checks for pilot onboarding."""

from __future__ import annotations

import asyncio
import base64
import re
from typing import Any

from pydantic import BaseModel, Field

try:
    import dns.asyncresolver
    import dns.resolver
    _NO_ANSWER = (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN)
except ImportError:  # pragma: no cover - exercised only in incomplete envs
    _NO_ANSWER = ()

    class _MissingAsyncResolver:
        async def resolve(self, *_args: Any, **_kwargs: Any) -> list[Any]:
            raise RuntimeError("dnspython is not installed")

    class _MissingDNS:
        asyncresolver = _MissingAsyncResolver()

    dns = _MissingDNS()  # type: ignore[assignment]
else:
    import dns  # type: ignore[no-redef]


# Common DKIM selectors we can probe without knowing the provider's exact one.
# Google Workspace uses "google"; Microsoft "selector1/2"; others vary.
_DKIM_SELECTORS = ("google", "default", "selector1", "selector2", "s1", "k1", "dkim", "mail")


class PreflightResult(BaseModel):
    is_safe_to_send: bool
    failure_reasons: list[str] = Field(default_factory=list)
    # Non-blocking advisories (e.g. DKIM, which is selector-specific and can't be
    # asserted with certainty). Surfaced so the operator fixes it before volume.
    warnings: list[str] = Field(default_factory=list)


def _tags(record: str) -> dict[str, str] | None:
    tags = {}
    for item in record.strip().rstrip(";").split(";"):
        name, separator, value = item.partition("=")
        key = name.strip().lower()
        if not separator or not key or key in tags:
            return None
        tags[key] = value.strip()
    return tags


def _usable_dkim_key(record: str) -> bool:
    """Check published key material. This cannot verify signing or alignment."""
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import load_der_public_key

    tags = _tags(record)
    if not tags or not tags.get("p") or tags.get("v", "DKIM1") != "DKIM1":
        return False
    if "v" in tags and next(iter(tags)) != "v":
        return False
    try:
        key = base64.b64decode("".join(tags["p"].split()), validate=True)
        algorithm = tags.get("k", "rsa").lower()
        if algorithm == "ed25519":
            return len(key) == 32
        if algorithm != "rsa":
            return False
        public_key = load_der_public_key(key)
        return isinstance(public_key, rsa.RSAPublicKey) and public_key.key_size >= 1024
    except (ValueError, UnsupportedAlgorithm):
        return False


class DeliverabilityPreflight:
    """Check records at the specified domain. Neither a signing nor a placement test."""

    async def verify_domain(self, domain: str) -> PreflightResult:
        normalized_domain = domain.strip().lower().rstrip(".")
        try:
            normalized_domain = normalized_domain.encode("idna").decode("ascii")
        except UnicodeError:
            normalized_domain = ""
        labels = normalized_domain.split(".")
        if len(labels) < 2 or len(normalized_domain) > 253 or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels
        ):
            return PreflightResult(is_safe_to_send=False, failure_reasons=["Enter a valid sending domain."])

        failure_reasons: list[str] = []
        warnings: list[str] = []
        spf_records, dmarc_records, *dkim_answers = await asyncio.gather(
            self._lookup_txt(normalized_domain),
            self._lookup_txt(f"_dmarc.{normalized_domain}"),
            *(self._lookup_txt(f"{s}._domainkey.{normalized_domain}") for s in _DKIM_SELECTORS),
        )
        if spf_records is None:
            failure_reasons.append("SPF lookup failed. Retry when DNS is available.")
        else:
            spf = [r for r in spf_records if re.match(r"^v=spf1(?: |$)", r, re.IGNORECASE)]
            if not spf:
                failure_reasons.append("SPF missing")
            elif len(spf) > 1:
                failure_reasons.append("Multiple SPF records. Publish one SPF policy.")
            elif len(spf[0].split()) == 1 or spf[0].lower().split()[1:] == ["-all"]:
                failure_reasons.append("SPF does not authorize any sender.")
            elif any(term in {"all", "+all"} for term in spf[0].lower().split()):
                failure_reasons.append("SPF authorizes every sender. Restrict the sending sources.")

        if dmarc_records is None:
            failure_reasons.append("DMARC lookup failed. Retry when DNS is available.")
        else:
            policies = [r for r in dmarc_records if re.match(r"^v\s*=\s*DMARC1\s*(?:;|$)", r)]
            if not policies:
                failure_reasons.append("DMARC missing")
            elif len(policies) > 1:
                failure_reasons.append("Multiple DMARC records. Publish one DMARC policy.")
            else:
                tags = _tags(policies[0])
                if not tags or tags.get("p", "").lower() not in {"none", "quarantine", "reject"}:
                    failure_reasons.append("Publish an explicit DMARC policy of none, quarantine or reject.")

        # A custom selector may exist. A timeout, missing key or a revoked key
        # is never positive evidence that this mailbox signs its messages.
        if not any(
            answer and len(answer) == 1 and _usable_dkim_key(answer[0]) for answer in dkim_answers
        ):
            if any(answer is None for answer in dkim_answers):
                warnings.append("DKIM lookup incomplete. Retry or verify the signing selector with your provider.")
            else:
                warnings.append("No usable DKIM key on common selectors. Verify the selector for this mailbox.")

        return PreflightResult(
            is_safe_to_send=not failure_reasons,
            failure_reasons=failure_reasons,
            warnings=warnings,
        )

    async def _lookup_txt(self, qname: str) -> list[str] | None:
        try:
            answers = await dns.asyncresolver.resolve(qname, "TXT")
        except _NO_ANSWER:
            return []
        except Exception:
            return None
        return [self._record_to_text(record) for record in answers]

    @staticmethod
    def _record_to_text(record: Any) -> str:
        strings = getattr(record, "strings", None)
        if strings is not None:
            return "".join(
                part.decode("utf-8", errors="ignore") if isinstance(part, bytes) else str(part)
                for part in strings
            )

        to_text = getattr(record, "to_text", None)
        if callable(to_text):
            return str(to_text()).replace('"', "")
        return str(record).replace('"', "")
