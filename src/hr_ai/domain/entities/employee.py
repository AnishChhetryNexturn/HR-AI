from pydantic import BaseModel, ConfigDict, Field


class Employee(BaseModel):
    """Employee data used by the assistant."""

    model_config = ConfigDict(frozen=True)

    employee_id: str
    name: str
    email: str
    department: str
    job_title: str
    manager_id: str | None = None
    attributes: dict[str, str] = Field(default_factory=dict)
