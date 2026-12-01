from typing import Any

import httpx


class GeminiEmbeddingProvider:
    """Gemini embeddings adapter; model and dimension come from configuration."""

    def __init__(
        self,
        api_key: str,
        model: str,
        dimension: int,
        base_url: str = "https://generativelanguage.googleapis.com",
    ) -> None:
        if not api_key:
            raise ValueError("Gemini embedding provider requires an API key")
        self.api_key = api_key
        self.model = model
        self.dimension = dimension
        self.base_url = base_url.rstrip("/")

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        with httpx.Client(timeout=20.0) as client:
            for text in texts:
                url = f"{self.base_url}/v1beta/models/{self.model}:embedContent"
                response = client.post(
                    url,
                    params={"key": self.api_key},
                    json={
                        "model": f"models/{self.model}",
                        "content": {"parts": [{"text": text}]},
                        "outputDimensionality": self.dimension,
                    },
                )
                response.raise_for_status()
                payload: dict[str, Any] = response.json()
                values = payload.get("embedding", {}).get("values", [])
                if not isinstance(values, list) or len(values) != self.dimension:
                    raise ValueError("Gemini returned an embedding with the wrong dimension")
                vectors.append([float(value) for value in values])
        return vectors
