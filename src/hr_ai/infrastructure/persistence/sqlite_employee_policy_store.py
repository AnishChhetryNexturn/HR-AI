"""Employee-scoped policy passage storage backed by a local SQLite database."""

import hashlib
import os
import platform
import sqlite3
from contextlib import closing
from pathlib import Path

from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.ports.employee_policy_store import EmployeePolicyStore
from hr_ai.domain.services.policy_search import rank_policy_chunks


class SQLiteEmployeePolicyStore(EmployeePolicyStore):
    """Persist imported policy passages outside the repository, per employee."""

    def __init__(self, database_path: Path | None = None) -> None:
        self.database_path = database_path or self._default_database_path()
        self.database_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(self.database_path.parent, 0o700)
        with closing(sqlite3.connect(self.database_path, timeout=30)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS employee_policy_chunks (
                    employee_key TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    chunk_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    text TEXT NOT NULL,
                    PRIMARY KEY (employee_key, document_id, chunk_id)
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS employee_policy_chunks_owner
                ON employee_policy_chunks (employee_key)
                """
            )
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    @staticmethod
    def _default_database_path() -> Path:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "HR-AI" / "policy_documents.sqlite3"
        data_home = os.environ.get("XDG_DATA_HOME")
        if data_home:
            return Path(data_home) / "hr-ai" / "policy_documents.sqlite3"
        if platform.system() == "Darwin":
            return (
                Path.home()
                / "Library"
                / "Application Support"
                / "HR-AI"
                / ("policy_documents.sqlite3")
            )
        return Path.home() / ".local" / "share" / "hr-ai" / "policy_documents.sqlite3"

    @staticmethod
    def _employee_key(employee_id: str) -> str:
        if not employee_id.strip():
            raise ValueError("An employee ID is required for policy storage")
        return hashlib.sha256(employee_id.encode("utf-8")).hexdigest()

    def replace_documents(
        self,
        employee_id: str,
        documents: dict[str, list[PolicyChunk]],
    ) -> None:
        employee_key = self._employee_key(employee_id)
        with closing(sqlite3.connect(self.database_path, timeout=30)) as connection, connection:
            for document_id, chunks in documents.items():
                connection.execute(
                    """
                    DELETE FROM employee_policy_chunks
                    WHERE employee_key = ? AND document_id = ?
                    """,
                    (employee_key, document_id),
                )
                connection.executemany(
                    """
                    INSERT INTO employee_policy_chunks
                        (employee_key, document_id, chunk_id, source, text)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (employee_key, document_id, chunk.chunk_id, chunk.source, chunk.text)
                        for chunk in chunks
                    ],
                )

    def imported_document_ids(self, employee_id: str) -> set[str]:
        with closing(sqlite3.connect(self.database_path, timeout=30)) as connection:
            rows = connection.execute(
                "SELECT DISTINCT document_id FROM employee_policy_chunks WHERE employee_key = ?",
                (self._employee_key(employee_id),),
            )
            return {row[0] for row in rows}

    def imported_document_names(self, employee_id: str) -> dict[str, str]:
        with closing(sqlite3.connect(self.database_path, timeout=30)) as connection, connection:
            rows = connection.execute(
                "SELECT DISTINCT document_id, source FROM employee_policy_chunks "
                "WHERE employee_key = ?",
                (self._employee_key(employee_id),),
            )
            return dict(rows)

    def retrieve(
        self,
        employee_id: str,
        query: str,
        limit: int | None,
        *,
        document_ids: set[str] | None = None,
    ) -> list[PolicyChunk]:
        if document_ids == set():
            return []
        employee_key = self._employee_key(employee_id)
        with closing(sqlite3.connect(self.database_path, timeout=30)) as connection, connection:
            rows = connection.execute(
                """
                SELECT chunk_id, source, text, document_id
                FROM employee_policy_chunks
                WHERE employee_key = ?
                """,
                (employee_key,),
            ).fetchall()
        chunks = [
            PolicyChunk(chunk_id=str(row[0]), source=str(row[1]), text=str(row[2]), score=0)
            for row in rows
            if document_ids is None or row[3] in document_ids
        ]
        return rank_policy_chunks(chunks, query, limit)
