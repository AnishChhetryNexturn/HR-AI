import hashlib
import math


class FakeEmbeddingProvider:
    """Deterministic fixed-dimension embedding adapter for tests and offline use."""

    def __init__(self, dimension: int = 256) -> None:
        self.dimension = dimension

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            vector = [
                ((digest[index % len(digest)] / 255.0) * 2.0 - 1.0)
                for index in range(self.dimension)
            ]
            norm = math.sqrt(sum(value * value for value in vector))
            vectors.append([value / norm for value in vector])
        return vectors
