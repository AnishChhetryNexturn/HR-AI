"""Copy existing SQLite employee policy imports into PostgreSQL."""

import argparse
import sqlite3
from contextlib import closing
from itertools import groupby
from pathlib import Path

import psycopg

from hr_ai.container import _initialize_postgres
from hr_ai.infrastructure.persistence.postgres_employee_policy_store import (
    create_postgres_employee_policy_store,
)
from hr_ai.infrastructure.persistence.sqlite_employee_policy_store import SQLiteEmployeePolicyStore
from hr_ai.settings import Settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sqlite", type=Path, default=SQLiteEmployeePolicyStore._default_database_path()
    )
    parser.add_argument("--apply", action="store_true", help="Copy rows to PostgreSQL")
    parser.add_argument("--verify", action="store_true", help="Compare copied rows with SQLite")
    parser.add_argument(
        "--backfill", action="store_true", help="Embed PostgreSQL chunks missing vectors"
    )
    args = parser.parse_args()
    if sum((args.apply, args.verify, args.backfill)) > 1:
        parser.error("Choose only one of --apply, --verify, or --backfill")
    if args.backfill:
        settings = Settings.from_yaml()
        if settings.database.get("mode") != "postgres":
            parser.error("Set HR_AI_DATABASE_MODE=postgres before backfilling")
        store = create_postgres_employee_policy_store(settings)
        if store.embeddings is None:
            parser.error("Configure the Gemini embedding provider before backfilling")
        count = 0
        with psycopg.connect(store.database_url, autocommit=True) as target:
            while True:
                batch = target.execute(
                    "SELECT employee_key, document_id, chunk_id, text FROM employee_policy_chunks "
                    "WHERE embedding IS NULL LIMIT 64"
                ).fetchall()
                if not batch:
                    break
                vectors = store._embed([row[3] for row in batch])
                with target.transaction(), target.cursor() as cursor:
                    cursor.executemany(
                        "UPDATE employee_policy_chunks SET embedding = %s::vector "
                        "WHERE employee_key = %s AND document_id = %s AND chunk_id = %s "
                        "AND text = %s AND embedding IS NULL",
                        [(vector, *row) for row, vector in zip(batch, vectors, strict=True)],
                    )
                    count += cursor.rowcount
        print(f"Backfilled {count} policy chunk embeddings.")
        return
    if not args.sqlite.is_file():
        parser.error("The SQLite policy database does not exist at the selected path")

    uri = args.sqlite.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as source:
        rows = source.execute(
            "SELECT employee_key, document_id, chunk_id, source, text "
            "FROM employee_policy_chunks ORDER BY employee_key, document_id, chunk_id"
        ).fetchall()
    documents = {(row[0], row[1]) for row in rows}
    print(f"Found {len(rows)} chunks in {len(documents)} employee documents.")
    if not args.apply and not args.verify:
        print("Preview only. Use --apply to copy the data.")
        return

    settings = Settings.from_yaml()
    if settings.database.get("mode") != "postgres":
        parser.error("Set HR_AI_DATABASE_MODE=postgres before migrating")
    store = create_postgres_employee_policy_store(settings)
    if args.verify:
        mismatches = 0
        with psycopg.connect(store.database_url) as target:
            for (employee_key, document_id), group in groupby(
                rows, key=lambda row: (row[0], row[1])
            ):
                expected = set(group)
                actual = set(target.execute(
                    "SELECT employee_key, document_id, chunk_id, source, text "
                    "FROM employee_policy_chunks WHERE employee_key = %s AND document_id = %s",
                    (employee_key, document_id),
                ).fetchall())
                mismatches += len(expected - actual)
        if mismatches:
            raise SystemExit(f"Verification failed: {mismatches} chunks differ or are missing.")
        print(f"Verified all {len(rows)} source chunks and employee document associations.")
        return
    _initialize_postgres(store.database_url)
    copied = 0
    with psycopg.connect(store.database_url) as target:
        for (employee_key, document_id), group in groupby(rows, key=lambda row: (row[0], row[1])):
            document_rows = list(group)
            exists = target.execute(
                "SELECT 1 FROM employee_policy_chunks "
                "WHERE employee_key = %s AND document_id = %s LIMIT 1",
                (employee_key, document_id),
            ).fetchone()
            if exists:
                continue
            vectors = store._embed([row[4] for row in document_rows])
            store.insert_rows(target, document_rows, vectors, skip_existing=True)
            copied += len(document_rows)
    print(f"Copied {copied} chunks. Existing PostgreSQL documents were preserved.")


if __name__ == "__main__":
    main()
