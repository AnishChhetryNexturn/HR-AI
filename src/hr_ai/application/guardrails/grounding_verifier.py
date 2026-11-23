from collections.abc import Iterable

from hr_ai.application.runtime import RuntimeServices


def has_citations(answer: str, sources: Iterable[str]) -> bool:
    """Return whether an answer cites at least one retrieved source."""
    return any(f"[{source}]" in answer for source in sources)


def verify_answer(services: RuntimeServices, answer: str, evidence: str) -> bool:
    """Ask the configured verifier role whether an evidence-bound answer is supported."""
    template = (services.config_dir / "prompts" / "verifier.md").read_text(encoding="utf-8")
    verdict = services.llm.generate(
        "verifier", f"{template}\nDRAFT: {answer}\nPOLICY_EXCERPTS:\n{evidence}"
    )
    normalized_verdict = verdict.strip().lower()
    verdict_word = (
        normalized_verdict.split(maxsplit=1)[0].rstrip(".,:;") if normalized_verdict else ""
    )
    return verdict_word == "supported"
