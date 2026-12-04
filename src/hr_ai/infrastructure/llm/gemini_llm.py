"""Google Gemini implementation of the language-model port."""

from collections.abc import Mapping
from urllib.parse import quote

import httpx

from hr_ai.domain.errors import IntegrationError
from hr_ai.infrastructure.observability.timing import timed_stage


class GeminiLLM:
    """Generate role-specific text through the Gemini generateContent API."""

    _API_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        api_key: str,
        models: Mapping[str, str],
        timeout_seconds: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("Gemini API key must not be empty")
        if not models or any(not name.strip() for name in models.values()):
            raise ValueError("Gemini models must define non-empty role names")
        self._api_key = api_key
        self._models = dict(models)
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = client is None

    def generate(self, role: str, prompt: str) -> str:
        """Generate one response using the configured model for a role."""
        try:
            model = self._models[role]
        except KeyError as exc:
            raise ValueError(f"No Gemini model configured for role {role!r}") from exc

        try:
            with timed_stage(f"llm.gemini.{role}"):
                response = self._client.post(
                    f"{self._API_URL}/{quote(model, safe='')}:generateContent",
                    headers={"x-goog-api-key": self._api_key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0},
                    },
                )
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            raise IntegrationError(
                f"Gemini request failed for role {role!r} with HTTP {status_code}",
                provider_code="gemini",
                status_code=status_code,
            ) from exc
        except httpx.HTTPError as exc:
            raise IntegrationError(
                f"Gemini connection failed for role {role!r} ({type(exc).__name__})",
                provider_code="gemini",
            ) from exc
        except ValueError as exc:
            raise RuntimeError("Gemini returned an invalid JSON response") from exc

        if not isinstance(payload, dict):
            raise RuntimeError("Gemini response did not contain generated text")
        candidates = payload.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise RuntimeError("Gemini response did not contain a generated candidate")
        candidate = candidates[0]
        content = candidate.get("content") if isinstance(candidate, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            raise RuntimeError("Gemini response did not contain generated text")
        text = "\n".join(
            part["text"]
            for part in parts
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ).strip()
        if not text:
            raise RuntimeError("Gemini response did not contain generated text")
        return text

    def close(self) -> None:
        """Close the HTTP client when this adapter owns it."""
        if self._owns_client:
            self._client.close()
