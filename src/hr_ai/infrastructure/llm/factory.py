from collections.abc import Callable, Mapping

from hr_ai.domain.ports.llm_provider import LLMProvider

LLMFactory = Callable[[dict[str, str] | None], LLMProvider]


def create_llm(
    provider: str,
    factories: Mapping[str, LLMFactory],
    scripted: dict[str, str] | None = None,
) -> LLMProvider:
    """Construct a configured language-model adapter from the composition-root registry."""
    try:
        factory = factories[provider]
    except KeyError as exc:
        raise ValueError(f"Unknown LLM provider {provider!r}") from exc
    return factory(scripted)
