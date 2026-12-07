import string

from hr_ai.domain.entities.policy import PolicyChunk

_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "do",
    "does",
    "for",
    "how",
    "i",
    "is",
    "it",
    "me",
    "more",
    "of",
    "on",
    "or",
    "the",
    "tell",
    "to",
    "what",
    "you",
}


def rank_policy_chunks(
    chunks: list[PolicyChunk],
    query: str,
    limit: int | None,
) -> list[PolicyChunk]:
    """Rank passages by query-term overlap."""
    punctuation = str.maketrans({char: " " for char in string.punctuation})
    terms = set(query.lower().translate(punctuation).split()) - _STOPWORDS
    ranked: list[PolicyChunk] = []
    for chunk in chunks:
        words = set(chunk.text.lower().translate(punctuation).split())
        score = len(terms & words) / max(len(terms), 1)
        if score > 0:
            ranked.append(chunk.model_copy(update={"score": score}))
    ordered = sorted(ranked, key=lambda item: item.score, reverse=True)
    return ordered if limit is None else ordered[:limit]
