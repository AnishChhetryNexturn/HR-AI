from typing import TypedDict

from hr_ai.domain.entities.employee import Employee


class GraphState(TypedDict, total=False):
    """Typed state passed through the conversation graph."""

    employee_id: str
    employee: Employee
    message: str
    intent: str
    response: str
    citations: list[str]
    grounding_passed: bool
    pending_changes: dict[str, str]
    conversation: list[dict[str, str]]
