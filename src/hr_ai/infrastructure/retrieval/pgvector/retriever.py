from hr_ai.domain.entities.policy import PolicyChunk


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

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def retrieve(self, query: str, limit: int) -> list[PolicyChunk]:
        # TODO(phase-2): Execute the hybrid query and map fused rows to policy chunks.
        raise NotImplementedError(
            "pgvector retrieval requires an initialized database and embedding provider"
        )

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
