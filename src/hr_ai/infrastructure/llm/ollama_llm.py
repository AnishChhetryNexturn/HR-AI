"""Local Ollama implementation of the language-model port."""

from collections.abc import Mapping

import httpx

from hr_ai.infrastructure.observability.timing import timed_stage


class OllamaLLM:
    """Generate role-specific text through a locally hosted Ollama server."""

    def __init__(
        self,
        base_url: str,
        models: Mapping[str, str],
        timeout_seconds: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not base_url.strip():
            raise ValueError("Ollama base URL must not be empty")
        if not models or any(not name.strip() for name in models.values()):
            raise ValueError("Ollama models must define non-empty role names")
        self._base_url = base_url.rstrip("/")
        self._models = dict(models)
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = client is None

    def generate(self, role: str, prompt: str) -> str:
        """Generate one response using the configured model for a role."""
        try:
            model = self._models[role]
        except KeyError as exc:
            raise ValueError(f"No Ollama model configured for role {role!r}") from exc

        try:
            with timed_stage(f"llm.ollama.{role}"):
                response = self._client.post(
                    f"{self._base_url}/api/generate",
                    json={
                        "model": model,
                        "prompt": prompt,
                        "stream": False,
                        "options": {"temperature": 0},
                    },
                )
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Ollama request failed for role {role!r}") from exc
        except ValueError as exc:
            raise RuntimeError("Ollama returned an invalid JSON response") from exc

        if not isinstance(payload, dict):
            raise RuntimeError("Ollama response did not contain generated text")
        generated = payload.get("response")
        if not isinstance(generated, str):
            raise RuntimeError("Ollama response did not contain generated text")
        return generated

    def close(self) -> None:
        """Close the HTTP client when this adapter owns it."""
        if self._owns_client:
            self._client.close()
