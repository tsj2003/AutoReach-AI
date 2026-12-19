"""Merge public, referenced Wikidata statements into the local technology snapshot."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DEST = Path(__file__).resolve().parents[1] / "dashboard/public/market/technology.json"
QUERY = """SELECT DISTINCT ?firm ?prop ?leader ?name ?start ?source WHERE {
  VALUES ?class { wd:Q1058914 wd:Q129238 wd:Q18388277 }
  ?firm wdt:P31 ?class .
  hint:Prior hint:runFirst true .
  ?firm wdt:P856 ?site ; wdt:P17 ?state .
  FILTER NOT EXISTS { ?firm wdt:P576 ?dissolved }
  VALUES (?prop ?claim) { (p:P169 ps:P169) (p:P112 ps:P112) (p:P488 ps:P488) }
  ?firm ?prop ?statement .
  ?statement a wikibase:BestRank ; ?claim ?leader .
  FILTER NOT EXISTS { ?statement pq:P582 ?end }
  ?leader wdt:P31 wd:Q5 ; rdfs:label ?name .
  FILTER(LANG(?name)="en")
  FILTER NOT EXISTS { ?leader wdt:P570 ?death }
  OPTIONAL { ?statement pq:P580 ?start }
  OPTIONAL { ?statement prov:wasDerivedFrom ?source }
} LIMIT 30000
"""
PROPERTIES = {"P112", "P169", "P488"}


def fetch():
    params = urlencode({"query": QUERY, "format": "json"})
    request = Request("https://query.wikidata.org/sparql?" + params, headers={
        "User-Agent": "AttainlyExplorer/1.0 (https://github.com/tsj2003/AutoReach-AI; public company index)",
        "Accept": "application/sparql-results+json",
    })
    with urlopen(request, timeout=65) as response:
        return json.load(response)


def build(index, source, stamp):
    if index.get("format") != 1 or not index.get("companies"):
        raise ValueError("Load the technology snapshot first.")
    bindings = source["results"]["bindings"]
    if not 0 < len(bindings) < 30000:
        raise ValueError("Empty or incomplete query response.")
    positions = set()
    for item in bindings:
        row = {k: v["value"] for k, v in item.items()}
        firm, prop, person = (row[key].rsplit("/", 1)[-1] for key in ("firm", "prop", "leader"))
        # Only statements with an attached reference qualify. A reference may
        # be historical. Do not describe a person as the current office holder.
        name = " ".join(row["name"].split())
        if (firm not in index["companies"] or prop not in PROPERTIES
                or not re.fullmatch("Q[0-9]+", person) or not re.fullmatch("Q[0-9]+", firm)
                or not re.fullmatch(r"https?://www.wikidata.org/reference/[a-zA-Z0-9-]+", row.get("source", ""))
                or not 1 < len(name) <= 120 or re.search(r"[\x00-\x1f<>@{}]|://", name)
                or (row.get("start") and row["start"][:10] > stamp.isoformat())):
            continue
        positions.add((firm, prop, person, name))
    groups = {}
    for firm, prop, person, name in sorted(positions):
        groups.setdefault(firm, []).append([prop, person, name])
    if not groups:
        raise ValueError("No referenced role statements match the directory.")
    return {**index, "leadership": {"asOf": stamp.isoformat(), "claims": groups}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bindings", type=Path, help="Full Wikidata SPARQL JSON response")
    parser.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--index", type=Path, default=DEST)
    parser.add_argument("--out", type=Path, default=DEST)
    args = parser.parse_args()
    if bool(args.as_of) != bool(args.bindings):
        parser.error("When using a saved query response, supply the UTC query date.")
    source = json.loads(args.bindings.read_bytes()) if args.bindings else fetch()
    index = json.loads(args.index.read_bytes())
    result = build(index, source, args.as_of or datetime.now(timezone.utc).date())
    claims = result["leadership"]["claims"]
    rows = [item for items in claims.values() for item in items]
    data = (json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    print(result["leadership"]["asOf"], len(claims), "companies", len(rows), "role statements",
          len({p[1] for p in rows}), "people", len(data), "bytes")
    if len(data) > 2 * 1024 * 1024:
        raise SystemExit("Review snapshot size before publishing.")
    args.out.write_bytes(data)


if __name__ == "__main__":
    main()
