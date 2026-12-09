from typing import Any, TypedDict

from hr_ai.domain.entities.employee import Employee


class GraphState(TypedDict, total=False):
    """Typed state passed through the conversation graph."""

    employee_id: str
    employee: Employee
    message: str
    original_message: str
    greeting: str
    intent: str
    structured_operation: dict[str, Any]
    structured_leave_draft: dict[str, Any]
    response: str
    citations: list[str]
    ensure_passed: bool
    pending_changes: dict[str, str]
    reporting_lead_preview: dict[str, str]
    leave_conflict_ids: list[str]
    last_submitted_request: dict[str, str]
    request_history: str
    previous_request_history: str
    awaiting_detail: str
    pending_status_id: str
    pending_status_service: str
    previous_operation: str
    absent_dates: list[str]
    pending_action: str
    pending_leave_message: str
    pending_regularization: dict[str, str]
    conversation: list[dict[str, str]]
