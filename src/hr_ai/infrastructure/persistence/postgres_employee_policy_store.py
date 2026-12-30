"""PostgreSQL storage and retrieval for employee policy documents."""

import re
from collections.abc import Sequence

import psycopg

from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.ports.embedding_provider import EmbeddingProvider
from hr_ai.infrastructure.persistence.sqlite_employee_policy_store import SQLiteEmployeePolicyStore
from hr_ai.settings import Settings


def create_postgres_employee_policy_store(settings: Settings) -> "PostgresEmployeePolicyStore":
    """Configure optional semantic retrieval using the existing embedding adapter."""
    provider = str(settings.embeddings.get("provider", "fake")).lower()
    embeddings: EmbeddingProvider | None = None
    dimension = int(settings.embeddings.get("dimension", 256))
    if provider == "gemini":
        from hr_ai.infrastructure.embeddings.gemini_embedding import GeminiEmbeddingProvider

        embeddings = GeminiEmbeddingProvider(
            api_key=settings.gemini.get("api_key", ""),
            model=str(settings.embeddings.get("model", "embedding-001")),
            dimension=dimension,
        )
    elif provider not in {"fake", "none"}:
        raise ValueError(f"Unknown employee policy embedding provider {provider!r}")
    return PostgresEmployeePolicyStore(
        str(settings.database.get("url", "")), embeddings=embeddings, dimension=dimension
    )


class PostgresEmployeePolicyStore:
    """Store passages by employee and document, with optional vector search."""

    def __init__(
        self, database_url: str, embeddings: EmbeddingProvider | None = None, dimension: int = 256
    ) -> None:
        if not database_url:
            raise ValueError("A PostgreSQL URL is required for employee policies")
        if dimension != 256:
            raise ValueError("Employee policy vectors currently require dimension 256")
        self.database_url = database_url
        self.embeddings = embeddings

    def replace_documents(
        self, employee_id: str, documents: dict[str, list[PolicyChunk]]
    ) -> None:
        employee_key = SQLiteEmployeePolicyStore._employee_key(employee_id)
        rows = [
            (employee_key, document_id, chunk.chunk_id, chunk.source, chunk.text)
            for document_id, chunks in documents.items()
            for chunk in chunks
        ]
        vectors = self._embed([row[4] for row in rows])
        with psycopg.connect(self.database_url) as connection:
            for document_id in documents:
                connection.execute(
                    "DELETE FROM employee_policy_chunks "
                    "WHERE employee_key = %s AND document_id = %s",
                    (employee_key, document_id),
                )
            self.insert_rows(connection, rows, vectors)

    def _embed(self, texts: list[str]) -> list[str | None]:
        if not self.embeddings or not texts:
            return [None] * len(texts)
        vectors = self.embeddings.embed(texts)
        if len(vectors) != len(texts) or any(len(vector) != 256 for vector in vectors):
            raise ValueError("Employee policy embeddings must contain 256 dimensions")
        return ["[" + ",".join(str(value) for value in vector) + "]" for vector in vectors]

    @staticmethod
    def insert_rows(
        connection: psycopg.Connection,
        rows: Sequence[tuple[str, str, str, str, str]],
        vectors: Sequence[str | None],
        *,
        skip_existing: bool = False,
    ) -> None:
        conflict = "DO NOTHING" if skip_existing else """
            DO UPDATE SET source = EXCLUDED.source, text = EXCLUDED.text,
                embedding = EXCLUDED.embedding
        """
        with connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO employee_policy_chunks
                    (employee_key, document_id, chunk_id, source, text, embedding)
                VALUES (%s, %s, %s, %s, %s, %s::vector)
                ON CONFLICT (employee_key, document_id, chunk_id)
                """ + conflict,
                [(*row, vector) for row, vector in zip(rows, vectors, strict=True)],
            )

    def imported_document_ids(self, employee_id: str) -> set[str]:
        return set(self.imported_document_names(employee_id))

    def imported_document_names(self, employee_id: str) -> dict[str, str]:
        with psycopg.connect(self.database_url) as connection:
            rows = connection.execute(
                "SELECT DISTINCT document_id, source FROM employee_policy_chunks "
                "WHERE employee_key = %s",
                (SQLiteEmployeePolicyStore._employee_key(employee_id),),
            ).fetchall()
        return dict(rows)

    def retrieve(
        self,
        employee_id: str,
        query: str,
        limit: int | None,
        *,
        document_ids: set[str] | None = None,
    ) -> list[PolicyChunk]:
        employee_key = SQLiteEmployeePolicyStore._employee_key(employee_id)
        if document_ids == set() or (limit is not None and limit <= 0):
            return []
        words = re.findall(r"\w+", query, flags=re.UNICODE)
        if not words:
            return []
        # Match any query term, allowing PostgreSQL's English dictionary to stem words.
        search = " OR ".join(words)
        vector = self._embed([query])[0] if self.embeddings else None
        params = {
            "employee": employee_key,
            "documents": sorted(document_ids) if document_ids is not None else None,
            "query": search,
            "vector": vector,
            "limit": limit,
        }
        with psycopg.connect(self.database_url) as connection:
            rows = connection.execute(
                """
                WITH query AS (SELECT websearch_to_tsquery('english', %(query)s) AS terms),
                text_results AS (
                    SELECT document_id, chunk_id,
                        ts_rank_cd(search_document, query.terms) AS rank
                    FROM employee_policy_chunks CROSS JOIN query
                    WHERE employee_key = %(employee)s
                      AND (%(documents)s::text[] IS NULL
                           OR document_id = ANY(%(documents)s::text[]))
                      AND search_document @@ query.terms
                    ORDER BY rank DESC
                    LIMIT %(limit)s
                ),
                vector_results AS (
                    SELECT document_id, chunk_id, 1 - (embedding <=> %(vector)s::vector) AS rank
                    FROM employee_policy_chunks
                    WHERE employee_key = %(employee)s AND embedding IS NOT NULL
                      AND %(vector)s::vector IS NOT NULL
                      AND (%(documents)s::text[] IS NULL
                           OR document_id = ANY(%(documents)s::text[]))
                    ORDER BY embedding <=> %(vector)s::vector
                    LIMIT %(limit)s
                ),
                scores AS (
                    SELECT document_id, chunk_id, rank / (rank + 0.01) AS score FROM text_results
                    UNION ALL
                    SELECT document_id, chunk_id, GREATEST(rank, 0) AS score FROM vector_results
                ),
                ranked AS (
                    SELECT document_id, chunk_id, MAX(score) AS score
                    FROM scores GROUP BY document_id, chunk_id
                )
                SELECT chunks.chunk_id, chunks.source, chunks.text, ranked.score
                FROM ranked JOIN employee_policy_chunks chunks
                  ON chunks.document_id = ranked.document_id AND chunks.chunk_id = ranked.chunk_id
                WHERE chunks.employee_key = %(employee)s
                ORDER BY ranked.score DESC, chunks.chunk_id
                LIMIT %(limit)s
                """,
                params,
            ).fetchall()
        return [
            PolicyChunk(chunk_id=row[0], source=row[1], text=row[2], score=float(row[3]))
            for row in rows
        ]
