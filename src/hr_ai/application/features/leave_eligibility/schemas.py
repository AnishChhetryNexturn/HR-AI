from pydantic import BaseModel, Field


class EligibilityInput(BaseModel):
    """Arguments accepted by the eligibility tool; identity is injected from graph state."""

    leave_type: str
    requested_days: float = Field(gt=0)
