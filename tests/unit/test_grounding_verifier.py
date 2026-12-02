from types import SimpleNamespace

import pytest

from hr_ai.application.guardrails.grounding_verifier import verify_answer


@pytest.mark.parametrize(
    ("verdict", "expected"),
    [
        ("supported", True),
        ("SUPPORTED — the excerpts substantiate the answer.", True),
        ("The answer is supported by the cited excerpts.", True),
        ("**supported**: the cited excerpts substantiate the answer.", True),
        ("unsupported: the excerpts do not support the answer.", False),
        ("The answer is not supported by the excerpts.", False),
        ("probably supported", False),
    ],
)
def test_verify_answer_parses_explicit_verdict_prefix(
    tmp_path,
    verdict: str,
    expected: bool,
) -> None:
    prompt_dir = tmp_path / "prompts"
    prompt_dir.mkdir()
    (prompt_dir / "verifier.md").write_text("Verify the answer.", encoding="utf-8")
    services = SimpleNamespace(
        config_dir=tmp_path,
        llm=SimpleNamespace(generate=lambda _role, _prompt: verdict),
    )

    assert verify_answer(services, "A policy answer.", "Policy evidence.") is expected
