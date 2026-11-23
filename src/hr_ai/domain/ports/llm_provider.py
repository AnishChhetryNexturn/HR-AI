from typing import Protocol


class LLMProvider(Protocol):
    """Generate text for a named application role."""

    def generate(self, role: str, prompt: str) -> str: ...
