"""Local triage for a known Gmail thread. No network or model calls in this module."""

from __future__ import annotations

import base64
import re
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr

from engine.llm.classifier import ClassificationResult


_OPT_OUT = re.compile(
    r"(?i)^(?:(?:no )?(?:thank you|thanks|hi|hello)[ ,]+(?:but )?)?(?:(?:please|kindly)[ ,]+)?(?:unsubscribe(?: me)?|remove me(?: from (?:your|this|the|all) (?:mailing )?lists?)?"
    r"|stop(?: (?:emailing|contacting|messaging) me)?|(?:do not|don['’]t) (?:email|contact|message) me(?: again)?"
    r"|take me off (?:this|your|the) list)(?:[ ,]*(?:please|thanks|thank you))?[.! ]*$"
)
_DECLINE = re.compile(r"(?i)^(?:no[, ]+(?:thanks|thank you)|not interested|not a fit)[!. ]*$")
_OOO = re.compile(r"(?i)\b(?:out of (?:the )?office|annual leave|vacation responder)\b")
_INTENT = re.compile(r"(?i)\b(?:demo|pricing|quote|meeting|schedule|calendar|interested|book a call|let['’]s talk)\b")


def address(value: str) -> str:
    return parseaddr(value or "")[1].strip().casefold()


def header(message: dict, name: str) -> str:
    headers = (message.get("payload") or {}).get("headers") or []
    return next((str(h.get("value") or "") for h in headers if str(h.get("name")).lower() == name.lower()), "")


def _parts(part: dict):
    if part.get("filename") or header({"payload": part}, "Content-Disposition").lower().startswith("attachment"):
        return
    yield part
    if part.get("mimeType", "").lower().startswith("multipart/"):
        for child in part.get("parts") or []:
            yield from _parts(child)


def _decoded(part: dict) -> bytes:
    data = (part.get("body") or {}).get("data") or ""
    if not data or len(data) > 1_000_000:
        return b""
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (ValueError, TypeError):
        return b""


def visible_reply(message: dict) -> str:
    """Prefer the current plain-text response. Do not send quoted history or attachments to a model."""
    payload = message.get("payload") or {}
    body = ""
    for part in _parts(payload):
        if part.get("mimeType", "").lower() == "text/plain":
            body = _decoded(part).decode("utf-8", "replace")
            if body:
                break
    if not body:
        body = message.get("snippet") or ""
    current = []
    for line in body.splitlines():
        line = line.strip()
        if line.startswith((">", "--", "-----Original Message-----")) or re.match(r"(?i)^on .+ wrote:$", line):
            break
        if line:
            current.append(line)
    return "\n".join(current)[:3000]


def delivery_status(message: dict, recipient: str) -> str | None:
    """Return failed, delayed or review for a DSN, otherwise None.

    Match RFC 3464 recipient blocks. An ordinary human subject is insufficient.
    """
    payload = message.get("payload") or {}
    parts = list(_parts(payload))
    statuses = [p for p in parts if p.get("mimeType", "").lower() == "message/delivery-status"]
    if statuses:
        matches = []
        for part in statuses:
            for raw in re.split(br"\r?\n\r?\n", _decoded(part)):
                fields = BytesParser(policy=policy.default).parsebytes(raw, headersonly=True)
                kind, _, target = str(fields.get("Final-Recipient", "")).partition(";")
                if kind.lower() == "rfc822" and target.strip().casefold() == recipient.casefold():
                    matches.append((str(fields.get("Action", "")).lower(), str(fields.get("Status", ""))))
        if len(matches) == 1:
            action, code = matches[0]
            code = re.sub(r"\s*\([^()]*\)\s*$", "", code.strip())
            if re.fullmatch(r"[45]\.\d{1,3}\.\d{1,3}", code):
                if action == "failed":
                    return "failed" if code.startswith("5.") else "transient_failure"
                if action == "delayed" and code.startswith("4."):
                    return "delayed"
        return "review"
    sender = address(header(message, "From")).split("@")[0]
    if sender not in {"mailer-daemon", "postmaster", "maildeliverysubsystem"} and not sender.startswith("microsoftexchange"):
        return None
    subject = header(message, "Subject").casefold()
    if any(word in subject for word in ("delay", "incomplete", "deferred")):
        return "delayed"
    if any(word in subject for word in ("failure", "undeliverable", "failed", "not delivered", "returned mail")):
        from engine.services.bounce_detector import extract_failed_recipient
        target = extract_failed_recipient(visible_reply(message))
        if target and target.casefold() == recipient.casefold():
            return "failed"
    return "review"


def explicit_opt_out(text: str) -> bool:
    """Require a standalone request in the current reply, never a quoted history line."""
    visible = visible_reply({"snippet": text})
    return any(_OPT_OUT.fullmatch(sentence.strip()) for sentence in re.split(r"(?<=[.!])\s+|\n", visible))


def local_classification(message: dict, text: str, *, allow_model: bool) -> ClassificationResult | None:
    """None delegates a potential buying conversation to the configured model for human review."""
    def result(label: str) -> ClassificationResult:
        return ClassificationResult(classification=label, suggested_reply="", fallback_used=False,
                                    estimated_cost_cents=0, error=None, cost_basis="local")

    auto = header(message, "Auto-Submitted").partition(";")[0].lower().strip()
    subject = header(message, "Subject")
    if auto and auto != "no":
        if auto == "auto-replied" and _OOO.search(subject):
            return result("out_of_office")
        return result("auto")
    if any(part.get("mimeType", "").lower() == "text/calendar" for part in _parts(message.get("payload") or {})):
        return result("needs_review")
    if explicit_opt_out(text):
        return result("do_not_contact")
    if re.fullmatch(r"(?i)(?:i am|i['’]m) out of (?:the )?office until [0-9]{4}-[0-9]{2}-[0-9]{2}\.?", text):
        return result("out_of_office")
    if _DECLINE.fullmatch(text):
        return result("not_interested")
    if _OOO.search(subject) and re.search(r"(?i)auto(?:matic)?[ -]?repl", subject):
        return result("auto")
    if not text or not allow_model or not _INTENT.search(text):
        return result("needs_review")
    if re.search(r"(?i)\b(?:no|not|never|avoid|stop|unsubscribe|remove me|decline|don['’]t)\b", text):
        return result("needs_review")
    return None


def deferred(raw: dict, now: datetime | None = None) -> bool:
    value = (raw or {}).get("next_send_after")
    if not value:
        return False
    try:
        after = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return True
    if not after.tzinfo:
        after = after.replace(tzinfo=timezone.utc)
    return after > (now or datetime.now(timezone.utc))
