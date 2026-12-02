from hr_ai.infrastructure.retrieval.pgvector.retriever import PgVectorPolicyRetriever


def test_normalized_hybrid_rrf_score_is_compatible_with_retrieval_threshold() -> None:
    top_rank_from_both_sources = 2 / 61

    score = PgVectorPolicyRetriever.normalize_score(
        top_rank_from_both_sources,
        rrf_k=60,
        source_count=2,
    )

    assert score == 1
    assert score >= 0.2


def test_text_only_rrf_score_is_normalized_against_one_source() -> None:
    top_text_rank = 1 / 61

    score = PgVectorPolicyRetriever.normalize_score(
        top_text_rank,
        rrf_k=60,
        source_count=1,
    )

    assert score == 1
