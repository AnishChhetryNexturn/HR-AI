import psycopg
from pgvector.psycopg import register_vector

from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.ports.embedding_provider import EmbeddingProvider


class PgVectorPolicyRetriever:
    """Hybrid vector/full-text retrieval placeholder with reciprocal-rank fusion."""

    HYBRID_QUERY = """
        WITH vector_results AS (
            SELECT chunk_id, row_number() OVER (ORDER BY embedding <=> %(embedding)s) AS rank
            FROM policy_chunks
            ORDER BY embedding <=> %(embedding)s
            LIMIT %(limit)s
        ),
        text_results AS (
            SELECT chunk_id, row_number() OVER (
                ORDER BY ts_rank_cd(
                    search_document, plainto_tsquery('english', %(query)s)
                ) DESC
            ) AS rank
            FROM policy_chunks
            WHERE search_document @@ plainto_tsquery('english', %(query)s)
            ORDER BY ts_rank_cd(
                search_document, plainto_tsquery('english', %(query)s)
            ) DESC
            LIMIT %(limit)s
        ),
        fused AS (
            SELECT chunk_id, sum(1.0 / (60 + rank)) AS score
            FROM (
                SELECT chunk_id, rank FROM vector_results
                UNION ALL
                SELECT chunk_id, rank FROM text_results
            ) ranked
            GROUP BY chunk_id
        )
        SELECT chunk_id, score FROM fused ORDER BY score DESC LIMIT %(limit)s
    """

    def __init__(
        self,
        database_url: str,
        embedding_provider: EmbeddingProvider,
    ) -> None:
        self.database_url = database_url
        self.embedding_provider = embedding_provider

    def retrieve(self, query: str, limit: int) -> list[PolicyChunk]:
        embeddings = self.embedding_provider.embed([query])
        if not embeddings:
            return []
        with psycopg.connect(self.database_url) as connection:
            register_vector(connection)
            with connection.cursor() as cursor:
                cursor.execute(
                    self.HYBRID_QUERY,
                    {"embedding": embeddings[0], "query": query, "limit": limit},
                )
                fused = cursor.fetchall()
                if not fused:
                    return []
                identifiers = [str(row[0]) for row in fused]
                cursor.execute(
                    "SELECT chunk_id, source, text FROM policy_chunks WHERE chunk_id = ANY(%s)",
                    (identifiers,),
                )
                rows = cursor.fetchall()
            score_by_id = {str(row[0]): float(row[1]) for row in fused}
            by_id = {str(row[0]): (str(row[1]), str(row[2])) for row in rows}
        return [
            PolicyChunk(
                chunk_id=identifier,
                text=by_id[identifier][1],
                source=by_id[identifier][0],
                score=score_by_id[identifier],
            )
            for identifier in identifiers
            if identifier in by_id
        ]

    def upsert(
        self,
        chunk_id: str,
        source: str,
        text: str,
        embedding: list[float],
    ) -> None:
        with psycopg.connect(self.database_url) as connection:
            register_vector(connection)
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO policy_chunks
                        (chunk_id, source, text, embedding)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (chunk_id)
                    DO UPDATE SET
                        source = EXCLUDED.source,
                        text = EXCLUDED.text,
                        embedding = EXCLUDED.embedding,
                        search_document = to_tsvector('english', EXCLUDED.text),
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    (chunk_id, source, text, embedding),
                )

    upsert_policy_chunk = upsert

    @staticmethod
    def reciprocal_rank_fusion(
        vector_ids: list[str], text_ids: list[str], k: int = 60
    ) -> list[str]:
        """Combine independently ranked vector and text result identifiers."""
        scores: dict[str, float] = {}
        for ranking in (vector_ids, text_ids):
            for rank, identifier in enumerate(ranking, start=1):
                scores[identifier] = scores.get(identifier, 0) + 1 / (k + rank)
        return sorted(scores, key=scores.__getitem__, reverse=True)
