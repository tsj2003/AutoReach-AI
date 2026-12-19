"""Refresh the CC0 company directory. Run once manually, inspect the diff, then rebuild Vite."""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import date, timezone, datetime
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

SOURCE = "https://query.wikidata.org/sparql"
DEST = Path(__file__).resolve().parents[1] / "dashboard/public/market/technology.json"
CLASSES = {"Q1058914": "software company", "Q129238": "startup company", "Q18388277": "technology company"}
QUERY = """SELECT ?firm ?name ?class ?country ?site ?industry WHERE {
  VALUES ?class { wd:Q1058914 wd:Q129238 wd:Q18388277 }
  ?firm wdt:P31 ?class .
  hint:Prior hint:runFirst true .
  ?firm wdt:P856 ?site ; wdt:P17 ?state .
  ?state wdt:P297 ?country .
  FILTER NOT EXISTS { ?firm wdt:P576 ?dissolved }
  OPTIONAL { ?firm wdt:P452 ?sector . ?sector rdfs:label ?industry . FILTER(LANG(?industry)="en") }
  ?firm rdfs:label ?name .
  FILTER(LANG(?name)="en")
} LIMIT 45000
"""


def fetch() -> list:
    request = Request(SOURCE + "?" + urlencode({"query": QUERY, "format": "json"}), headers={
        "User-Agent": "AttainlyExplorer/1.0 (https://github.com/tsj2003/AutoReach-AI; public company index)",
        "Accept": "application/sparql-results+json",
    })
    with urlopen(request, timeout=60) as response:
        return json.load(response)["results"]["bindings"]


def build(bindings: list, stamp: date) -> dict:
    if not 0 < len(bindings) < 45000:
        raise ValueError("Empty or incomplete result. Check coverage before publishing.")
    companies = defaultdict(lambda: defaultdict(set))
    for result in bindings:
        row = {k: v["value"] for k, v in result.items()}
        try:
            site = urlsplit(row["site"])
        except ValueError:
            continue
        domain = (site.hostname or "").removeprefix("www.").lower()
        qid = row["firm"].rsplit("/", 1)[-1]
        name, country = row["name"].strip(), row["country"]
        if (not re.fullmatch("Q[0-9]+", qid) or not re.fullmatch("[A-Z]{2}", country)
                or not 1 < len(name) <= 150 or re.search(r"[\x00-\x1f{}<>@]", name)
                or site.scheme not in {"http", "https"} or site.username or len(domain) > 180
                or not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63}", domain)
                or domain in {"linkedin.com", "facebook.com", "youtube.com", "twitter.com", "instagram.com",
                              "github.com", "x.com", "sites.google.com"}):
            continue
        record = companies[qid]
        record["name"].add(name)
        record["domains"].add(domain)
        record["locations"].add(country)
        record["type"].add(CLASSES[row["class"].rsplit("/", 1)[-1]])
        topic = row.get("industry", "").strip()
        if 1 < len(topic) <= 85 and not re.search(r"[\x00-\x1f{}<>@]", topic):
            record["topics"].add(topic)
    rows = {}
    for qid, record in sorted(companies.items()):
        domains = record["domains"]
        # Don't arbitrarily present a single domain when the source lists several.
        domain = next(iter(domains)) if len(domains) == 1 else ""
        rows[qid] = [min(record["name"]), domain, sorted(record["locations"]),
                      sorted(record["topics"]), sorted(record["type"])]
    return {"format": 1, "archiveDate": stamp.isoformat(), "source": "https://www.wikidata.org/wiki/Wikidata:Licensing",
            "credit": "Wikidata · selected structured statements, grouped by entity. CC0.", "companies": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bindings", type=Path, help="Reuse the query bindings from a prior run")
    parser.add_argument("--as-of", type=date.fromisoformat, help="Date of the saved query (UTC)")
    parser.add_argument("--out", type=Path, default=DEST)
    args = parser.parse_args()
    if bool(args.bindings) != bool(args.as_of):
        parser.error("A stored response requires its observed date.")
    records = json.loads(args.bindings.read_text(encoding="utf-8")) if args.bindings else fetch()
    result = build(records, args.as_of or datetime.now(timezone.utc).date())
    raw = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    rows = result["companies"].values()
    print(result["archiveDate"], len(records), "statements", len(rows), "companies",
          len({c for r in rows for c in r[2]}), "countries", sum("IN" in r[2] for r in rows), "in India",
          sum("US" in r[2] for r in rows), "in the US", len(raw), "bytes")
    if not rows or len(raw) > 2 * 1024 * 1024:
        raise SystemExit("Review coverage and payload size before replacing the index.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(raw)
