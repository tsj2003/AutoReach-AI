"""Build a bounded, reproducible company index from the official CORDIS ZIP.

Download https://cordis.europa.eu/data/cordis-HORIZONprojects-csv.zip manually.
Run python3 scripts/build_market_index.py /path/to/archive.zip and review the diff.
Only factual company and grant fields and EuroSciVoc classifications are used.
No objectives, contact detail, street, VAT number, grant value or full text.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

SOURCE = "https://data.europa.eu/data/datasets/cordis-eu-research-projects-under-horizon-europe-2021-2027"
DEST = Path(__file__).resolve().parents[1] / "dashboard/public/market/cordis.json"
# Restrict the index to private organisations with a recognised legal form.
# This favours precision over coverage, particularly for sole traders.
CORPORATE = re.compile(
    r"\b(?:GMBH|MBH|AG|KG|SASU?|SARL|SA|S[. ]?A|SLU?|S[. ]?L[. ]?U?|SPA|S[. ]?P[. ]?A|S[. ]?R[. ]?L|"
    r"SRLS|BV|B[. ]V|NV|N[. ]V|AB|OYJ?|APS|AS|EHF|LDA|LTD[A]?|LIMITED|INC|PLC|LLC|LLP|CORP(?:ORATION)?|"
    r"KFT|SRO|S[. ]?R[. ]?O|OU|OÜ|DOO|SPOLKA|SP Z O[. ]?O|SOCIEDAD LIMITADA|AKTIENGESELLSCHAFT|"
    r"AKTIEBOLAG|SOCIETA A RESPONSABILITA LIMITATA|SOCIETE ANONYME|ANONIM SIRKETI)\b", re.I,
)
TOKEN = re.compile(r"[\x00-\x1f\x7f@<>{}]")
DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def website(text: str) -> str:
    try:
        domain = urlsplit(text if "://" in text else "//" + text).hostname or ""
    except ValueError:
        return ""
    domain = domain.lower().removeprefix("www.")
    if not DOMAIN.fullmatch(domain) or len(domain) > 200 or "@" in text:
        return ""
    return domain


def valid(text: str, limit: int = 150) -> bool:
    return bool(text.strip() and len(text) <= limit and not TOKEN.search(text))


def build(archive: Path) -> dict:
    excluded = Counter()
    with ZipFile(archive) as source:
        def records(table):
            info = source.getinfo(table + ".csv")
            if info.file_size > 150_000_000:
                raise ValueError("Unexpectedly large source table")
            with io.TextIOWrapper(source.open(info), encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream, delimiter=";")
                for row in reader:
                    if None in row or None in row.values():
                        excluded[table + "_wrong_width"] += 1
                        continue
                    yield row

        stamp = date(*source.getinfo("project.csv").date_time[:3])
        projects, topics = {}, defaultdict(set)
        for p in records("project"):
            if p["status"] != "SIGNED" or not re.fullmatch(r"\d{9}", p["id"]):
                continue
            try:
                signed, start, end = (date.fromisoformat(p[key]) for key in ("ecSignatureDate", "startDate", "endDate"))
            except ValueError:
                excluded["bad_date"] += 1
                continue
            if not (date(stamp.year-1, 1, 1) <= signed <= stamp < end and start < end) or p["terminationDate"]:
                continue
            if not valid(p["acronym"], 65):
                continue
            projects[p["id"]] = [p["acronym"].strip(), signed.isoformat(), start.isoformat(), end.isoformat()]
        for t in records("euroSciVoc"):
            label = t["euroSciVocTitle"].strip()
            if t["projectID"] in projects and valid(label, 85):
                topics[t["projectID"]].add(label)
        companies, links = {}, set()
        for o in records("organization"):
            firm, project, name = o["organisationID"], o["projectID"], " ".join(o["name"].split())
            if (o["activityType"] != "PRC" or o["role"] not in {"coordinator", "participant"}
                    or o["endOfParticipation"] != "false" or not topics.get(project)):
                continue
            if (not re.fullmatch(r"\d{9}", firm) or not valid(name) or not CORPORATE.search(name)
                    or not re.fullmatch("[A-Z]{2}", o["country"])):
                excluded["outside_company_filter"] += 1
                continue
            country = {"UK": "GB", "EL": "GR"}.get(o["country"], o["country"])
            office = [name, country, website(o["organizationURL"])]
            companies[firm] = max(companies.get(firm, office), office, key=lambda x: (bool(x[2]), x[0], x[1], x[2]))
            links.add((firm, project, {"true": True, "false": False}.get(o["SME"]), o["role"]))
        used = {p for _, p, _, _ in links}
        result = {
            "format": 1, "source": SOURCE, "archiveDate": stamp.isoformat(),
            "credit": "© European Union, CORDIS. Filtered, grouped and normalised by Attainly.",
            "license": "https://creativecommons.org/licenses/by/4.0/",
            "archiveSha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            "companies": dict(sorted(companies.items())),
            "projects": {p: [*projects[p], sorted(topics[p])] for p in sorted(used)},
            "links": sorted(links, key=lambda x: tuple(map(str, x))),
        }
        print("Excluded", dict(excluded))
        return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--out", type=Path, default=DEST)
    args = cli.parse_args()
    index = build(args.archive)
    content = json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    print(index["archiveDate"], index["archiveSha256"])
    print({k: len(index[k]) for k in ("companies", "projects", "links")}, len(content), "bytes")
    if not index["companies"] or len(content) > 2 * 1024 * 1024:
        raise SystemExit("Review coverage and payload size before replacing the index.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(content)
