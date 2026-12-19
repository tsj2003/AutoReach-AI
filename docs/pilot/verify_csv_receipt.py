"""Recalculate an Attainly pilot CSV receipt and optional blocklists offline.

Python 3.10+ standard library. No Attainly imports, JS, network or writes.
Use the latest client receipt and every ORIGINAL export in any order.
Exit 0 means the supplied file evidence agrees, even for an open or held case.
No exit code authorizes sending. Do not connect this program to a sender.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
import sys

MIB = 1024 * 1024
FORMAT = "attainly.agency.receipt.v1"
TEST_DOMAIN = re.compile(r"(?:^|\.)(?:test|invalid|example|localhost|example\.(?:net|org|com))$")
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
LOCAL_PART = re.compile(r"[a-z0-9_][a-z0-9_.+%'!-]{0,63}")


class Stop(Exception):
    """Only our fixed messages may reach the terminal. Never print a row or file path."""


def require(ok, reason):
    if not ok:
        raise Stop(reason)


def read(path, limit):
    require(path.is_file() and 0 < path.stat().st_size <= limit, "Check file availability and size.")
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    require(0 < len(raw) <= limit, "The selected file changed or exceeds the limit.")
    return raw


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def unique_fields(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "Duplicate field in receipt.")
    return obj


def read_receipt(path):
    record = json.loads(read(path, MIB).decode("utf-8-sig"), object_pairs_hook=unique_fields)
    data = record["data"]
    require(set(record) == {"sha256", "data"} and sha256(canonical(data)).hexdigest() == record["sha256"],
            "Receipt checksum mismatch. Use the original client JSON.")
    require(data["format"] == FORMAT and data["mode"] == "lists" and data["sample"] is False,
            "Use a non-guided client CSV receipt. Verify campaign JSON and the built-in example in the app.")
    require(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", data["id"]), "Invalid review ID.")
    require(isinstance(data["rounds"], list) and 1 <= len(data["rounds"]) <= 3, "The CSV offer covers one to three checks.")
    return data


def parse_csv(raw):
    # Standard-library CSV parsing and set operations are independent of the browser.
    csv.field_size_limit(512 * 1024)
    rows = (r for r in csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True) if r)
    labels = [s.strip().lower() for s in next(rows, [])]
    require(1 <= len(labels) <= 256 and len(set(labels)) == len(labels), "Missing or duplicate headings.")
    flag = None
    if len(labels) == 1 and labels[0] in {"email", "email address", "suppressed_email"}:
        column, kind = 0, "Email opt-outs"
    elif {"lead email", "is unsubscribed"}.issubset(labels):
        column, kind = labels.index("lead email"), "Smartlead unsubscribe flags"
        flag = labels.index("is unsubscribed")
    elif set(labels) == {"_id", "value", "source", "createdat"}:
        column, kind = labels.index("value"), "lemlist email variables"
    else:
        raise Stop("Unsupported CSV headings. Use the agreed opt-out export.")
    blocks = set()
    count = positive = 0
    for count, row in enumerate(rows, 1):
        require(count <= 100_000, "One CSV exceeds the 100,000-row offer.")
        require(len(row) == len(labels), "Column count mismatch.")
        if flag is not None:
            value = row[flag].strip().lower()
            if value in {"0", "false", "no"}:
                continue
            require(value in {"1", "true", "yes"}, "Unknown withdrawal flag.")
        email = row[column].strip().lower()
        local, _, domain = email.partition("@")
        require(len(email) <= 254 and LOCAL_PART.fullmatch(local) and ".." not in local and not local.endswith(".")
                and "." in domain and all(LABEL.fullmatch(s) for s in domain.split(".")),
                "Unsupported blocked address or a rule that needs separate review.")
        positive += 1
        blocks.add(email)
    require(count, "An empty file cannot establish scope.")
    return blocks, {"type": kind, "bytes": len(raw), "sha256": sha256(raw).hexdigest(),
                    "counts": {"rows": count, "suppressions": positive},
                    "distinctStops": len(blocks), "duplicates": positive - len(blocks)}


def blocklist(items):
    return ("suppressed_email\r\n" + "".join(s + "\r\n" for s in sorted(items))).encode("ascii")


def timestamp(when):
    instant = datetime.fromisoformat(when.removesuffix("Z"))
    require(instant.isoformat(timespec="milliseconds") + "Z" == when and instant.tzinfo is None,
            "Check the UTC receipt timestamps.")
    return when


def statement(note):
    if note is None:
        return None
    for name in ("minutes", "baseline"):
        value = note[name]
        if name == "baseline" and value is None:
            continue
        require(type(value) is int and 1 <= value <= 20160, "Invalid time entry.")
    require(type(note["finding"]) is bool, "Missing client finding declaration.")
    return {"at": timestamp(note["at"]), "finding": note["finding"],
            "minutes": note["minutes"], "baseline": note["baseline"]}


def replay(data, files):
    def pick(descriptor):
        key = descriptor["sha256"]
        require(key in files and key not in seen, "A required original is missing, repeated or changed.")
        seen.add(key)
        return files[key]

    seen = set()
    original, source = pick(data["source"])
    require(original, "The original needs at least one withdrawal.")
    known = previous = original
    calculated = []
    repairs = set()
    for entry in data["rounds"]:
        current, summary = pick(entry["file"])
        require(summary["sha256"] not in repairs, "A repair file was used as a later export.")
        require(not current or not current.isdisjoint(known), "No overlap. Recheck client scope.")
        new = current - known
        restored = (known - previous) & current
        lost = previous - current
        known = known | current
        require(len(known) <= 250_000, "Too many distinct withdrawals in this case.")
        missing = known - current
        note = statement(entry["attestation"])
        require(not missing or note is None, "An unresolved check cannot be reviewed.")
        calculated.append({
            "file": summary, "checkedAt": timestamp(entry["checkedAt"]), "destinationCount": len(current),
            "known": len(known), "newBlocks": len(new), "lost": len(lost), "restored": len(restored),
            "missing": len(missing), "counts": {"missing_stop": len(missing)} if missing else {},
            "documented": [], "attestation": note,
        })
        for addresses in (known, missing):
            if addresses:
                repairs.add(sha256(blocklist(addresses)).hexdigest())
        previous = current
    status = "hold" if missing else "reviewed" if note else "awaiting_review"
    computed = {
        "format": FORMAT, "id": data["id"], "mode": "lists", "sample": False,
        "training": any(TEST_DOMAIN.search(s.split("@")[1]) for s in known),
        "source": source, "rounds": calculated, "expectedOptOuts": len(original), "expectedContacts": None,
        "status": status,
    }
    require(canonical(data) == canonical(computed), "The calculated history differs from the receipt.")
    return known, missing


def verify(args):
    data = read_receipt(args.receipt)
    require(len(args.originals) == len(data["rounds"]) + 1, "Supply the original and every destination CSV exactly once.")
    files = {}
    for path in args.originals:
        records, summary = parse_csv(read(path, 32 * MIB))
        require(summary["sha256"] not in files, "Duplicate file selection.")
        files[summary["sha256"]] = records, summary
    known, missing = replay(data, files)
    if args.earlier:
        earlier = read_receipt(args.earlier)
        require(earlier["id"] == data["id"] and earlier["source"] == data["source"],
                "The earlier receipt belongs to a different review.")
        replay(earlier, files)
        require(len(earlier["rounds"]) <= len(data["rounds"]), "A newer receipt is required.")
        for first, last in zip(earlier["rounds"], data["rounds"]):
            # A later declaration for a previously open round is allowed.
            if first["attestation"] is None:
                last = {**last, "attestation": None}
            require(first == last, "Earlier checks or a previous review statement have changed.")
    if args.combined:
        require(read(args.combined, 64 * MIB) == blocklist(known), "The combined blocklist differs from the originals.")
    if args.missing:
        require(missing and read(args.missing, 64 * MIB) == blocklist(missing), "The missing-only CSV does not match this round.")
    print("FILE MATCH.", "PRACTICE." if data["training"] else "CSV.", "Recorded state", data["status"])
    for n, row in enumerate(data["rounds"], 1):
        print(f"Check {n}. Known {row['known']}, at destination {row['destinationCount']}, missing {row['missing']}.")
    if args.earlier:
        print("Earlier checks retained", len(earlier["rounds"]))
    else:
        print("No earlier receipt compared. Omitted history cannot be ruled out.")
    if args.combined:
        print("Combined blocklist matches byte for byte.")
    if args.missing:
        print("Missing-only blocklist matches byte for byte.")
    print("No authority to send. Check owner, scope, live records and reviewer statements separately.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path, help="Latest redacted client receipt JSON")
    parser.add_argument("originals", nargs="+", type=Path, help="Original and destination CSVs in any order")
    parser.add_argument("--earlier", type=Path, help="A receipt already held by the client")
    parser.add_argument("--combined", type=Path, help="Optional DO-NOT-CONTACT combined CSV from this check")
    parser.add_argument("--missing", type=Path, help="Optional DO-NOT-CONTACT missing CSV from this check")
    try:
        verify(parser.parse_args())
    except Stop as error:
        print("STOP.", error, file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, csv.Error, RecursionError, OverflowError):
        print("STOP. Could not verify file structure, encoding or local access. Keep the case paused.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
