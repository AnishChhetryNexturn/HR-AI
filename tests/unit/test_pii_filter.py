from pathlib import Path

from hr_ai.application.guardrails.pii_filter import mask_pii
from hr_ai.settings import Settings

ROOT = Path(__file__).parents[2]


def test_pii_mask_patterns_are_loaded_from_configuration() -> None:
    settings = Settings.from_yaml(ROOT / "config" / "app.yaml")
    patterns = settings.logging["pii_patterns"]
    assert isinstance(patterns, list)
    masked = mask_pii("Contact alex@example.test or +1-555-0101.", patterns)
    assert "alex@example.test" not in masked
    assert "+1-555-0101" not in masked
