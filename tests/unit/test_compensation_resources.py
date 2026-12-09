from pathlib import Path

import pytest

from hr_ai.application.features.compensation_resources.tools import (
    format_resource_response,
    load_resources,
)


def test_configured_destinations_have_distinct_links() -> None:
    resources = load_resources(Path(__file__).parents[2] / "config")
    assert len(resources) == 13
    assert len({entry["url"] for entry in resources.values()}) == 13
    assert "#travel/travelexpenses/listview" in format_resource_response(resources["travel_expense"])


@pytest.mark.parametrize("url", ["javascript:alert(1)", "https://people.zoho.in.example.org/path"])
def test_unsafe_destination_is_rejected(tmp_path: Path, url: str) -> None:
    (tmp_path / "compensation_resources.yaml").write_text(
        f"resources:\n  - id: example\n    title: Example\n    url: {url}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Invalid or duplicate Zoho destination"):
        load_resources(tmp_path)


def test_unknown_destination_refers_to_hr_without_link() -> None:
    response = format_resource_response(None)
    assert "contact HR" in response
    assert "https://" not in response
