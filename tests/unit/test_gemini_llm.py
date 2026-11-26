import json

import httpx
import pytest

from hr_ai.domain.errors import IntegrationError
from hr_ai.infrastructure.llm.gemini_llm import GeminiLLM


def test_gemini_llm_uses_role_model_and_returns_generated_text() -> None:
    seen: list[tuple[str, str, dict[str, object]]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                str(request.url),
                request.headers["x-goog-api-key"],
                json.loads(request.content),
            )
        )
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Hello"}, {"text": "there"}]}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(respond))
    llm = GeminiLLM("test-key", {"answer": "gemini-test"}, client=client)
    assert llm.generate("answer", "Respond warmly") == "Hello\nthere"
    assert seen == [
        (
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent",
            "test-key",
            {
                "contents": [{"parts": [{"text": "Respond warmly"}]}],
                "generationConfig": {"temperature": 0},
            },
        )
    ]
    client.close()


def test_gemini_llm_requires_api_key_and_configured_role() -> None:
    with pytest.raises(ValueError, match="API key"):
        GeminiLLM("", {"answer": "gemini-test"})

    client = httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(200)))
    llm = GeminiLLM("test-key", {"answer": "gemini-test"}, client=client)
    with pytest.raises(ValueError, match="No Gemini model configured"):
        llm.generate("router", "Choose an intent")
    client.close()


def test_gemini_llm_surfaces_api_errors_and_missing_text() -> None:
    error_client = httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(429)))
    llm = GeminiLLM("test-key", {"answer": "gemini-test"}, client=error_client)
    with pytest.raises(IntegrationError, match="HTTP 429") as error:
        llm.generate("answer", "prompt")
    assert error.value.provider_code == "gemini"
    assert error.value.status_code == 429
    error_client.close()

    empty_client = httpx.Client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={"candidates": []}))
    )
    llm = GeminiLLM("test-key", {"answer": "gemini-test"}, client=empty_client)
    with pytest.raises(RuntimeError, match="generated candidate"):
        llm.generate("answer", "prompt")
    empty_client.close()
