"""Read one review queue in a trusted operator shell. No schema changes or outreach."""
from __future__ import annotations

import argparse
import json
import os
import sys

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from engine.storage.evidence import OFFER, read_removals, read_requests


def report(dsn, *, contacts=False, removals=False):
    url = make_url(dsn)
    if url.get_backend_name() not in ("postgresql", "postgres"):
        raise ValueError("The operator queue requires PostgreSQL.")
    engine = create_engine(url.set(drivername="postgresql+psycopg"), poolclass=NullPool)
    try:
        with engine.begin() as db:
            db.exec_driver_sql("SET TRANSACTION READ ONLY")
            db.exec_driver_sql("SET LOCAL statement_timeout = '5s'")
            result = read_removals(db, contacts=contacts) if removals else read_requests(db, contacts=contacts)
            label = {"queue": "data-removal"} if removals else {"offer": OFFER}
            return {**label, "active_requests": len(result) if contacts else result,
                    **({"requests": result} if contacts else {})}
    finally:
        engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--removals", action="store_true", help="Check data-removal requests separately.")
    parser.add_argument("--contacts", action="store_true",
                        help="Include requesters in a private interactive terminal only.")
    args = parser.parse_args(argv)
    if args.contacts and not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.error("Contact details require a private interactive terminal.")
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        parser.error("Use an operator shell with a read-only PostgreSQL DATABASE_URL.")
    try:
        result = report(dsn, contacts=args.contacts, removals=args.removals)
    except Exception:
        parser.exit(1, "Cannot read this queue. Check the PostgreSQL connection and schema.\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
