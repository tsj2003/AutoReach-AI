"""A small, shared view of public, attributed remote hiring activity.

Queries are a fixed menu. No workspace data or free text leaves Attainly.
https://himalayas.app/api and https://himalayas.app/terms#api
"""
from __future__ import annotations

import json
import re
import time
from collections import deque
from threading import Lock

import httpx

TOPICS = ("All roles", "Sales", "Marketing", "Customer success", "Software engineer",
          "Operations", "Data science", "Product manager", "Finance", "Design", "Recruiter")
JOB_URL = re.compile(r"https://himalayas\.app/companies/([a-z0-9-]{1,180})/jobs/[a-z0-9-]{1,320}")
SEARCH = "https://himalayas.app/jobs/api/search"
HOUR = 3600


class HiringUnavailable(RuntimeError):
    def __init__(self, retry_after: int = 60):
        self.retry_after = retry_after


def _download(topic: str, page: int) -> list:
    params = {"sort": "recent", "page": page, "ai_training": "hide"}
    if topic != TOPICS[0]:
        params["q"] = topic
    with httpx.stream("GET", SEARCH, params=params, timeout=5.0, follow_redirects=False,
                      headers={"Accept": "application/json", "User-Agent": "Attainly/1.0 (company explorer)"}) as response:
        if response.status_code == 429:
            delay = response.headers.get("retry-after", "")
            raise HiringUnavailable(max(60, int(delay)) if re.fullmatch(r"[0-9]{1,8}", delay) else HOUR)
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > 2_000_000:
                raise HiringUnavailable()
        body = json.loads(data)
        if not isinstance(body, dict) or not isinstance(body.get("jobs"), list) or len(body["jobs"]) > 20:
            raise HiringUnavailable()
        return body["jobs"]


def _text(value, limit: int) -> str:
    return " ".join(value.split()) if isinstance(value, str) and 0 < len(value) <= limit else ""


def _tags(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(term for item in value[:100] if (term := _text(item, 85))))


def _facts(jobs: list, now: int) -> list[dict]:
    result = {}
    for job in jobs:
        if not isinstance(job, dict):
            continue
        url = _text(job.get("guid"), 550)
        match = JOB_URL.fullmatch(url)
        name, title = _text(job.get("companyName"), 150), _text(job.get("title"), 240)
        updated, expires = job.get("pubDate"), job.get("expiryDate")
        if (not match or match[1] != job.get("companySlug") or not title or not name
                or any(c in name for c in "@{}<>")
                or type(updated) is not int or type(expires) is not int
                or not 0 < updated <= now < expires < 4_102_444_800):
            continue
        result[url] = dict(key=match[1], name=name, title=title, url=url,
                           updated=updated, expires=expires, topics=_tags(job.get("categories")),
                           locations=_tags(job.get("locationRestrictions")))
    if jobs and not result:
        # An empty page and a page of unusable records mean different things.
        raise HiringUnavailable()
    return list(result.values())


class HiringFeed:
    """At most 11 topics x 3 pages per web process. No polling or paid key."""

    def __init__(self, fetch=_download, clock=time.time):
        self.fetch, self.clock = fetch, clock
        self._lock = Lock()
        self._pages = {}
        self._inflight = set()
        self._attempts = deque()
        self._retry_at = 0

    def page(self, topic: str, page: int) -> dict:
        if topic not in TOPICS or not 1 <= page <= 3:
            raise ValueError("Choose a listed role and page 1 to 3.")
        key = (topic, page)
        with self._lock:
            now = int(self.clock())
            cached = self._pages.get(key)
            if cached and now - cached["checked"] < HOUR:
                return self._visible(cached, now)
            while self._attempts and now - self._attempts[0] >= 60:
                self._attempts.popleft()
            if now < self._retry_at or len(self._attempts) >= 6 or key in self._inflight:
                delay = max(1, self._retry_at - now, self._attempts[0] + 60 - now if len(self._attempts) >= 6 else 3)
                return self._fallback(cached, now, delay)
            self._inflight.add(key)
            self._attempts.append(now)
        try:
            jobs = self.fetch(topic, page)
            now = int(self.clock())
            facts = _facts(jobs, now)
            entry = {"checked": now, "items": facts, "more": bool(jobs) and page < 3}
            with self._lock:
                self._pages[key] = entry
            return self._visible(entry, now)
        except (httpx.HTTPError, ValueError, HiringUnavailable) as exc:
            delay = exc.retry_after if isinstance(exc, HiringUnavailable) else 60
            with self._lock:
                self._retry_at = max(self._retry_at, int(self.clock()) + delay)
            return self._fallback(cached, int(self.clock()), delay)
        finally:
            with self._lock:
                self._inflight.discard(key)

    @staticmethod
    def _visible(entry, now):
        return {**entry, "items": [item for item in entry["items"] if item["expires"] > now], "stale": False}

    def _fallback(self, cached, now, delay):
        if cached and now - cached["checked"] < 6 * HOUR:
            response = self._visible(cached, now)
            if response["items"]:
                return {**response, "stale": True, "retry_after": delay}
        raise HiringUnavailable(delay) from None


feed = HiringFeed()
