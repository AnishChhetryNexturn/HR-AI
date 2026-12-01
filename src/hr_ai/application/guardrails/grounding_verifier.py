import logging
import re
from collections.abc import Iterable
from typing import Literal

from hr_ai.application.runtime import RuntimeServices

logger = logging.getLogger(__name__)
_VERDICT_PATTERN = re.compile(
    r"^\s*(?:[-*`#>]+\s*)?(?:verdict\s*[:\-]\s*)?"
    r"(?:(?:the\s+)?(?:answer|draft|response)(?:\s+is|:)?\s+)?"
    r"(supported|unsupported)\b",
    re.IGNORECASE,
)


def has_citations(answer: str, sources: Iterable[str]) -> bool:
    """Return whether an answer cites at least one retrieved source."""
    return any(f"[{source}]" in answer for source in sources)


def verify_answer(services: RuntimeServices, answer: str, evidence: str) -> bool:
    """Ask the configured verifier role whether an evidence-bound answer is supported."""
    template = (services.config_dir / "prompts" / "verifier.md").read_text(encoding="utf-8")
    verdict = services.llm.generate(
        "verifier", f"{template}\nDRAFT: {answer}\nPOLICY_EXCERPTS:\n{evidence}"
    )
    classification = _classify_verdict(verdict)
    logger.info("Policy verifier returned %s", classification)
    return classification == "supported"


def _classify_verdict(verdict: str) -> Literal["supported", "unsupported", "unrecognized"]:
    match = _VERDICT_PATTERN.match(verdict)
    if match is None:
        return "unrecognized"
    return "supported" if match.group(1).lower() == "supported" else "unsupported"
