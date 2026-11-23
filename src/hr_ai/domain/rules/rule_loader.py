from pathlib import Path
from typing import TypeVar

import yaml
from pydantic import BaseModel

from hr_ai.domain.errors import RuleConfigurationError

ModelT = TypeVar("ModelT", bound=BaseModel)


def load_yaml_model(path: Path, model: type[ModelT]) -> ModelT:
    """Load and validate a YAML file as a Pydantic configuration model."""
    try:
        with path.open(encoding="utf-8") as file:
            data = yaml.safe_load(file)
        if not isinstance(data, dict):
            raise RuleConfigurationError(f"Expected a YAML mapping in {path}")
        return model.model_validate(data)
    except (OSError, yaml.YAMLError, ValueError) as exc:
        raise RuleConfigurationError(f"Could not load rules from {path}: {exc}") from exc
