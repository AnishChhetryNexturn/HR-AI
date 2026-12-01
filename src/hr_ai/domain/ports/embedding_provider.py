from typing import Protocol


class EmbeddingProvider(Protocol):
    """Create deterministic or vendor-provided embeddings for policy text."""

    def embed(self, texts: list[str]) -> list[list[float]]: ...
