from pydantic import BaseModel, ConfigDict, Field


class LeaveCategoryRule(BaseModel):
    """Configuration for one leave category, optionally deferring limits to the HRMS."""

    model_config = ConfigDict(frozen=True)

    entitlement_days: float | None = Field(default=None, ge=0)
    allow_carryover: bool = False
    requires_documentation_after_days: float | None = Field(default=None, ge=0)
    minimum_notice_days: int | None = Field(default=None, ge=0)
    backdate_window_days: int | None = Field(default=None, ge=0)
    max_days_per_month: float | None = Field(default=None, gt=0)
    max_days_per_week: float | None = Field(default=None, gt=0)
    max_days_per_year: float | None = Field(default=None, gt=0)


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
    rrf_k: int = Field(default=60, gt=0)
