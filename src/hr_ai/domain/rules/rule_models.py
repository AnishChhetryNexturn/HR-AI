from pydantic import BaseModel, ConfigDict, Field


class LeaveCategoryRule(BaseModel):
    """Configuration for one leave category."""

    model_config = ConfigDict(frozen=True)

    entitlement_days: float = Field(ge=0)
    allow_carryover: bool = False
    requires_documentation_after_days: float | None = Field(default=None, ge=0)


class LeaveRules(BaseModel):
    """Versioned leave configuration."""

    model_config = ConfigDict(frozen=True)

    version: str
    leave_categories: dict[str, LeaveCategoryRule]


class FieldPolicy(BaseModel):
    """Editable fields and validation constraints loaded from configuration."""

    model_config = ConfigDict(frozen=True)

    editable_fields: dict[str, dict[str, str | int | float | bool]]


class RetrievalRules(BaseModel):
    """Retrieval confidence policy."""

    model_config = ConfigDict(frozen=True)

    minimum_score: float = Field(ge=0, le=1)
    result_limit: int = Field(gt=0)
