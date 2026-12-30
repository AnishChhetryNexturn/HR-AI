import json

import httpx
import pytest

from hr_ai.domain.errors import IntegrationError
from hr_ai.infrastructure.llm.hosted_llm import AnthropicLLM, OpenAILLM


@pytest.mark.parametrize(
    ("adapter", "payload", "key_header"),
    [
        (
            OpenAILLM,
            {"output": [{"type": "message", "content": [{"type": "output_text", "text": "OK"}]}]},
            "authorization",
        ),
        (AnthropicLLM, {"content": [{"type": "text", "text": "OK"}]}, "x-api-key"),
    ],
)
def test_hosted_provider_role_requests(adapter, payload, key_header) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert "test-key" in request.headers[key_header]
        body = json.loads(request.content)
        assert body["model"] == "test-model"
        if adapter is OpenAILLM:
            assert body["input"] == "prompt"
        else:
            assert body["messages"][0]["content"] == "prompt"
        return httpx.Response(200, json=payload)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        llm = adapter("test-key", {"router": "test-model"}, client=client)
        assert llm.generate("router", "prompt") == "OK"
        with pytest.raises(ValueError, match="model configured"):
            llm.generate("answer", "prompt")


@pytest.mark.parametrize("adapter", [OpenAILLM, AnthropicLLM])
def test_hosted_provider_reports_http_errors(adapter) -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(429))) as client:
        llm = adapter("test-key", {"answer": "test-model"}, client=client)
        with pytest.raises(IntegrationError) as error:
            llm.generate("answer", "prompt")
        assert error.value.status_code == 429
