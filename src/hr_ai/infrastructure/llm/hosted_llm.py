"""OpenAI and Anthropic implementations of the language-model port."""

from collections.abc import Mapping

import httpx

from hr_ai.domain.errors import IntegrationError
from hr_ai.infrastructure.observability.timing import timed_stage


class HostedLLM:
    """Share client lifecycle and error handling for hosted providers."""

    provider: str
    endpoint: str

    def __init__(
        self,
        api_key: str,
        models: Mapping[str, str],
        timeout_seconds: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError(f"{self.provider} API key must not be empty")
        if not models or any(not model.strip() for model in models.values()):
            raise ValueError(f"{self.provider} models must define non-empty role names")
        self._api_key = api_key
        self._models = dict(models)
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = client is None

    def generate(self, role: str, prompt: str) -> str:
        """Generate text for one configured role."""
        try:
            model = self._models[role]
        except KeyError as exc:
            raise ValueError(f"No {self.provider} model configured for role {role!r}") from exc

        try:
            with timed_stage(f"llm.{self.provider}.{role}"):
                response = self._client.post(
                    self.endpoint,
                    headers=self.headers(),
                    json=self.request_body(model, prompt),
                )
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            raise IntegrationError(
                f"{self.provider} request failed for role {role!r} with HTTP {status_code}",
                provider_code=self.provider,
                status_code=status_code,
            ) from exc
        except httpx.HTTPError as exc:
            raise IntegrationError(
                f"{self.provider} connection failed for role {role!r} ({type(exc).__name__})",
                provider_code=self.provider,
            ) from exc
        except ValueError as exc:
            raise RuntimeError(f"{self.provider} returned an invalid JSON response") from exc

        text = self.response_text(payload)
        if not text.strip():
            raise RuntimeError(f"{self.provider} response did not contain generated text")
        return text.strip()

    def headers(self) -> dict[str, str]:
        raise NotImplementedError

    def request_body(self, model: str, prompt: str) -> dict[str, object]:
        raise NotImplementedError

    def response_text(self, payload: object) -> str:
        raise NotImplementedError

    def close(self) -> None:
        """Close the HTTP client when this adapter owns it."""
        if self._owns_client:
            self._client.close()


class OpenAILLM(HostedLLM):
    """Generate text using the OpenAI Responses API."""

    provider = "openai"
    endpoint = "https://api.openai.com/v1/responses"

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}"}

    def request_body(self, model: str, prompt: str) -> dict[str, object]:
        return {"model": model, "input": prompt, "store": False}

    def response_text(self, payload: object) -> str:
        if not isinstance(payload, dict) or not isinstance(payload.get("output"), list):
            return ""
        parts = []
        for item in payload["output"]:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            for part in content:
                if isinstance(part, dict) and part.get("type") == "output_text":
                    if isinstance(part.get("text"), str):
                        parts.append(part["text"])
        return "\n".join(parts)


class AnthropicLLM(HostedLLM):
    """Generate text using the Anthropic Messages API."""

    provider = "anthropic"
    endpoint = "https://api.anthropic.com/v1/messages"

    def headers(self) -> dict[str, str]:
        return {"x-api-key": self._api_key, "anthropic-version": "2023-06-01"}

    def request_body(self, model: str, prompt: str) -> dict[str, object]:
        return {
            "model": model,
            "max_tokens": 8192,
            "messages": [{"role": "user", "content": prompt}],
        }

    def response_text(self, payload: object) -> str:
        if not isinstance(payload, dict) or not isinstance(payload.get("content"), list):
            return ""
        return "\n".join(
            part["text"]
            for part in payload["content"]
            if isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("text"), str)
        )
