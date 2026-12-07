from pathlib import Path
from types import SimpleNamespace

from hr_ai.application.features.compensation_resources.tools import (
    find_requested_resource,
    format_resource_response,
)


def _services(config_dir: Path) -> SimpleNamespace:
    return SimpleNamespace(config_dir=config_dir)


def test_resource_alias_matches_longest_configured_title(tmp_path: Path) -> None:
    (tmp_path / "compensation_resources.yaml").write_text(
        "resources:\n"
        "  - title: Reimbursement\n"
        "    aliases: [reimbursement]\n"
        "    url: https://hr.example/reimburse\n"
        "  - title: Certification reimbursement\n"
        "    aliases: [certification reimbursement]\n"
        "    url: https://hr.example/certification\n",
        encoding="utf-8",
    )
    resource = find_requested_resource(
        _services(tmp_path), "Where is the certification reimbursement form?"
    )
    assert resource is not None
    assert resource["title"] == "Certification reimbursement"


def test_policy_questions_are_not_routed_to_resource_links(tmp_path: Path) -> None:
    (tmp_path / "compensation_resources.yaml").write_text(
        "resources:\n"
        "  - title: Certification reimbursement\n"
        "    aliases: [certification reimbursement]\n"
        "    url: https://hr.example/certification\n",
        encoding="utf-8",
    )
    assert (
        find_requested_resource(
            _services(tmp_path), "What is the certification reimbursement policy?"
        )
        is None
    )


def test_unconfigured_and_unsafe_urls_are_not_linked() -> None:
    resource = {"title": "Reimbursement form", "url": ""}
    assert "don't have a verified link" in format_resource_response(resource)
    unsafe = {"title": "Reimbursement form", "url": "javascript:alert(1)"}
    response = format_resource_response(unsafe)
    assert "javascript:" not in response
    assert "verified link" in response


def test_https_resource_is_formatted_as_markdown_link() -> None:
    response = format_resource_response(
        {"title": "Reimbursement form", "url": "https://hr.example/forms/reimburse"}
    )
    assert "[**Reimbursement form**](https://hr.example/forms/reimburse)" in response
