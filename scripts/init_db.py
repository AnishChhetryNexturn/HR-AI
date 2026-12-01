"""Initialize the PostgreSQL schema and verify pgvector."""

import os
import sys
from pathlib import Path

import psycopg


def init_database(database_url: str) -> None:
    if not database_url:
        raise ValueError("HR_AI_DATABASE_URL is required")
    schema = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "hr_ai"
        / "infrastructure"
        / "persistence"
        / "schema.sql"
    )
    sql = schema.read_text(encoding="utf-8")
    with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
        cursor.execute(sql)
        cursor.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        if cursor.fetchone() is None:
            raise RuntimeError("pgvector is not installed")


def main() -> None:
    url = os.getenv("HR_AI_DATABASE_URL", "")
    if not url:
        raise SystemExit("HR_AI_DATABASE_URL is required")
    try:
        init_database(url)
    except Exception as exc:
        raise SystemExit(f"Database initialization failed: {exc}") from exc


if __name__ == "__main__":
    sys.exit(main())
