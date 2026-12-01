from pathlib import Path

from hr_ai.container import build_container
from hr_ai.infrastructure.llm.gemini_llm import GeminiLLM
from hr_ai.settings import Settings

ROOT = Path(__file__).parents[2]


def test_yaml_settings_apply_nested_environment_overrides(monkeypatch) -> None:
    monkeypatch.setenv("HR_AI_ADAPTERS__EMPLOYEE_REPO", "zoho_people")
    monkeypatch.setenv("HR_AI_RETRIEVAL__MINIMUM_SCORE", "0.75")
    settings = Settings.from_yaml(ROOT / "config" / "app.yaml")
    assert settings.adapters["employee_repo"] == "zoho_people"
    assert settings.retrieval["minimum_score"] == 0.75


def test_default_zoho_scopes_include_policy_file_access(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("HR_AI_ZOHO_SCOPES", raising=False)

    settings = Settings.from_yaml(ROOT / "config" / "app.yaml")

    assert "ZOHOPEOPLE.files.ALL" in settings.zoho["scopes"].split(",")


def test_local_overlay_does_not_replace_main_adapter_selections() -> None:
    settings = Settings.from_yaml()
    assert settings.adapters["employee_repo"] == "mock"


def test_unknown_adapter_name_fails_with_port_context() -> None:
    settings = Settings.from_yaml(ROOT / "config" / "app.yaml")
    settings = settings.model_copy(
        update={"adapters": {**settings.adapters, "employee_repo": "unknown_adapter"}}
    )
    try:
        build_container(settings)
    except ValueError as exc:
        assert "Unknown adapter 'unknown_adapter' configured for 'employee_repo'" in str(exc)
    else:
        raise AssertionError("An unknown adapter was silently accepted")


def test_gemini_provider_can_be_selected_without_changing_application_graph() -> None:
    settings = Settings.from_yaml(ROOT / "config" / "app.yaml")
    adapters = {
        **settings.adapters,
        "auth": "mock",
        "employee_repo": "mock",
        "leave_repo": "mock",
        "attendance_repo": "mock",
        "llm_provider": "gemini",
    }
    settings = settings.model_copy(update={"adapters": adapters, "gemini": {"api_key": "test-key"}})

    container = build_container(settings)

    assert isinstance(container.llm, GeminiLLM)
