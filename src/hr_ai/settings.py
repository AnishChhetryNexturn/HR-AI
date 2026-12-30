"""Application settings loaded from YAML and environment variables."""

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated runtime configuration."""

    model_config = SettingsConfigDict(
        env_prefix="HR_AI_",
        env_nested_delimiter="__",
        env_file=".env",
        extra="ignore",
    )

    environment: str = "local"
    adapters: dict[str, str] = Field(default_factory=dict)
    auth: dict[str, str] = Field(default_factory=dict, repr=False)
    models: dict[str, dict[str, str]] = Field(default_factory=dict)
    llm: dict[str, str] = Field(default_factory=dict)
    gemini: dict[str, str] = Field(default_factory=dict, repr=False)
    openai: dict[str, str] = Field(default_factory=dict, repr=False)
    anthropic: dict[str, str] = Field(default_factory=dict, repr=False)
    embeddings: dict[str, Any] = Field(default_factory=dict)
    zoho: dict[str, Any] = Field(default_factory=dict, repr=False)
    retrieval: dict[str, float | int] = Field(default_factory=dict)
    features: dict[str, bool] = Field(default_factory=dict)
    logging: dict[str, str | bool | list[str]] = Field(default_factory=dict)
    database: dict[str, str] = Field(default_factory=dict)
    conversation_history_limit: int = Field(default=8, ge=0)
    config_dir: str = "config"
    hr_contacts_workbook: str = "data/hr-contacts.xlsx"
    hr_contacts_admin_employee_ids: str = ""
    regularization_status_diagnostics: bool = False
    regularization_approval_form_link_name: str = ""

    @classmethod
    def from_yaml(cls, path: Path | None = None) -> "Settings":
        """Load YAML configuration, expanding placeholders and applying env overrides."""
        env = {key: value for key, value in dotenv_values(".env").items() if value is not None}
        env.update(os.environ)
        default_dir = str(path.parent) if path else "config"
        config_dir = Path(env.get("HR_AI_CONFIG_DIR", default_dir))
        config_path = path or config_dir / "app.yaml"
        try:
            with config_path.open(encoding="utf-8") as file:
                data = yaml.safe_load(file)
        except (OSError, yaml.YAMLError) as exc:
            raise ValueError(
                f"Unable to load application configuration {config_path}: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise ValueError(f"Application configuration {config_path} must be a YAML mapping")

        def expand(value: Any) -> Any:
            if isinstance(value, dict):
                return {key: expand(item) for key, item in value.items()}
            if isinstance(value, list):
                return [expand(item) for item in value]
            if isinstance(value, str):
                output = value
                while "${" in output:
                    start = output.find("${")
                    end = output.find("}", start + 2)
                    if end < 0:
                        raise ValueError(f"Unclosed environment placeholder in {value!r}")
                    expression = output[start + 2 : end]
                    variable, separator, fallback = expression.partition(":-")
                    replacement = env.get(variable, fallback if separator else "")
                    output = output[:start] + replacement + output[end + 1 :]
                return output
            return value

        resolved = expand(data)
        local_path = config_dir / "app.local.yaml"
        if path is None and local_path.is_file():
            try:
                with local_path.open(encoding="utf-8") as file:
                    local = yaml.safe_load(file)
            except (OSError, yaml.YAMLError) as exc:
                raise ValueError(f"Unable to load local configuration {local_path}: {exc}") from exc
            if not isinstance(local, dict):
                raise ValueError(f"Local configuration {local_path} must be a YAML mapping")

            def merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
                result = dict(base)
                for key, value in override.items():
                    if isinstance(value, dict) and isinstance(result.get(key), dict):
                        result[key] = merge(result[key], value)
                    else:
                        result[key] = value
                return result

            resolved = merge(resolved, expand(local))
        resolved["config_dir"] = str(config_dir)
        if "HR_AI_ENV" in env:
            resolved["environment"] = env["HR_AI_ENV"]
        if "HR_AI_DATABASE_URL" in env:
            resolved.setdefault("database", {})["url"] = env["HR_AI_DATABASE_URL"]
        if "HR_AI_DATABASE_MODE" in env:
            resolved.setdefault("database", {})["mode"] = env["HR_AI_DATABASE_MODE"]
        if "HR_AI_LOG_LEVEL" in env:
            resolved.setdefault("logging", {})["level"] = env["HR_AI_LOG_LEVEL"]
        if "HR_AI_AUTH_MODE" in env:
            resolved.setdefault("adapters", {})["auth"] = env["HR_AI_AUTH_MODE"]
        if "HR_AI_LLM_PROVIDER" in env:
            resolved.setdefault("adapters", {})["llm_provider"] = env["HR_AI_LLM_PROVIDER"]
        for variable, raw_value in env.items():
            if not variable.startswith("HR_AI_") or "__" not in variable:
                continue
            path_parts = [part.lower() for part in variable.removeprefix("HR_AI_").split("__")]
            target: dict[str, Any] = resolved
            for part in path_parts[:-1]:
                nested = target.get(part)
                if not isinstance(nested, dict):
                    break
                target = nested
            else:
                existing = target.get(path_parts[-1])
                if isinstance(existing, bool):
                    converted: Any = raw_value.lower() in {"true", "1", "yes"}
                elif isinstance(existing, int):
                    converted = int(raw_value)
                elif isinstance(existing, float):
                    converted = float(raw_value)
                else:
                    converted = raw_value
                target[path_parts[-1]] = converted
        return cls.model_validate(resolved)


class ChatSettings(BaseModel):
    """Chat configuration shared across graph invocations."""

    model_config = ConfigDict(frozen=True)

    thread_id: str
    employee_id: str
