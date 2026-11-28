"""Safely reset the isolated PostgreSQL test schema before Alembic migration tests.

Refuses to run unless the target database name explicitly contains 'test', ensuring
production or SentinelQA databases can never be affected.
"""

from __future__ import annotations

import os
import sys
from urllib.parse import urlparse

import psycopg


def main() -> int:
    raw_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    if not raw_url:
        print("ERROR: TEST_DATABASE_URL / DATABASE_URL is not set.", file=sys.stderr)
        return 1

    pg_url = raw_url.replace("postgresql+psycopg://", "postgresql://")
    db_name = urlparse(pg_url).path.lstrip("/")
    if "test" not in db_name.lower():
        print(
            f"REFUSED: Database '{db_name}' does not look like a test database.",
            file=sys.stderr,
        )
        return 2

    with psycopg.connect(pg_url, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("DROP SCHEMA IF EXISTS public CASCADE;")
        cur.execute("CREATE SCHEMA public;")

    print(f"[DB Reset] Clean public schema prepared on '{db_name}'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
