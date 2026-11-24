import json

import httpx
import pytest

from hr_ai.infrastructure.llm.ollama_llm import OllamaLLM


def test_ollama_llm_uses_role_model_and_returns_generated_text() -> None:
    seen: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"response": "policy_qa"})

    client = httpx.Client(transport=httpx.MockTransport(respond))
    llm = OllamaLLM("http://localhost:11434/", {"router": "gemma3:1b"}, client=client)
    assert llm.generate("router", "Choose one intent") == "policy_qa"
    assert seen == [
        {
            "model": "gemma3:1b",
            "prompt": "Choose one intent",
            "stream": False,
            "options": {"temperature": 0},
        }
    ]
    client.close()


def test_ollama_llm_surfaces_unconfigured_role() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(200)))
    llm = OllamaLLM("http://localhost:11434", {"answer": "gemma3:1b"}, client=client)
    with pytest.raises(ValueError, match="No Ollama model configured"):
        llm.generate("router", "prompt")
    client.close()
