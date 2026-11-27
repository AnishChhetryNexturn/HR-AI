from datetime import date
from typing import Any

from langgraph.types import interrupt

from hr_ai.application.features.leave_request.tools import (
    parse_leave_draft,
    prepare_leave_request,
    submit_leave_request,
)
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.leave import LeaveDay, LeaveRequest
from hr_ai.domain.errors import ConflictError, NotFoundError


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, Any]:
        prior_message = state.get("pending_leave_message", "")
        combined_message = f"{prior_message} {state['message']}".strip()
        draft = parse_leave_draft(combined_message, services)
        if draft.clarification:
            intro = (
                "Yes, I can help you apply for leave. I'll ask you to confirm before submitting. "
                if not prior_message
                and state["message"].lower().startswith(("can you ", "could you "))
                else ""
            )
            invalid_date = draft.clarification.startswith("I couldn't read")
            return {
                "response": intro + draft.clarification,
                "pending_action": "" if invalid_date else "leave_request",
                "pending_leave_message": "" if invalid_date else combined_message,
            }

        try:
            prepared, _balance, eligibility = prepare_leave_request(
                services,
                state["employee_id"],
                draft.leave_type or "",
                draft.days,
            )
        except ValueError as exc:
            return {
                "response": str(exc),
                "pending_action": "",
                "pending_leave_message": "",
            }
        except NotFoundError:
            return {
                "response": "I couldn't find that leave type in your Zoho People account. "
                "Please check with your HR administrator.",
                "pending_action": "",
                "pending_leave_message": "",
            }

        if eligibility["eligible"] is not True:
            return {
                "response": (
                    f"I can't submit this request: {eligibility['reason']} "
                    f"You have {eligibility['available_days']:g} day(s) available."
                ),
                "pending_action": "",
                "pending_leave_message": "",
            }

        expected_days = [_serialize_day(day) for day in prepared.days]
        leave_name = _leave_name(services, prepared.leave_type)
        confirmation = interrupt(
            {
                "kind": "leave_request_confirmation",
                **(
                    {"intro": "Yes, I can help you apply for leave. Review the details below."}
                    if not prior_message
                    and state["message"].lower().startswith(("can you ", "could you "))
                    else {}
                ),
                "leave_type": leave_name,
                "start_date": prepared.start_date.isoformat(),
                "end_date": prepared.end_date.isoformat(),
                "requested_days": prepared.requested_days,
                "available_days": eligibility["available_days"],
                "days": expected_days,
            }
        )
        approved = confirmation is True or (
            isinstance(confirmation, dict) and confirmation.get("approved") is True
        )
        if not approved:
            return {
                "response": "No leave request was submitted.",
                "pending_action": "",
                "pending_leave_message": "",
            }
        if not isinstance(confirmation, dict) or confirmation.get("expected_days") != expected_days:
            return {
                "response": (
                    "The leave calendar or request changed. Please review the dates and start "
                    "the request again."
                ),
                "pending_action": "",
                "pending_leave_message": "",
            }

        try:
            submitted = submit_leave_request(services, prepared)
        except ConflictError:
            return {
                "response": (
                    "A leave request already exists for one or more of those dates. "
                    "Check your leave requests before trying again."
                ),
                "pending_action": "",
                "pending_leave_message": "",
            }
        return {
            "response": _submission_message(submitted, leave_name),
            "pending_action": "",
            "pending_leave_message": "",
        }

    return build_feature_subgraph(execute)


def _serialize_day(day: LeaveDay) -> dict[str, str | None]:
    return {
        "leave_date": day.leave_date.isoformat(),
        "duration": day.duration.value,
        "session": day.session.value if day.session else None,
    }


def _leave_name(services: RuntimeServices, leave_type: str) -> str:
    mappings = services.settings.zoho.get("leave_type_names", {})
    mapped = mappings.get(leave_type) if isinstance(mappings, dict) else None
    return mapped if isinstance(mapped, str) else leave_type.replace("_", " ").title()


def _submission_message(request: LeaveRequest, leave_name: str) -> str:
    amount = (
        str(int(request.requested_days))
        if request.requested_days.is_integer()
        else (f"{request.requested_days:g}")
    )
    dates = (
        _format_date(request.start_date)
        if request.start_date == request.end_date
        else f"{_format_date(request.start_date)} to {_format_date(request.end_date)}"
    )
    reference = f" Reference: **{request.request_id}**." if request.request_id else ""
    return (
        f"Your **{leave_name}** request for **{amount} day(s)** ({dates}) "
        f"was submitted for approval.{reference}"
    )


def _format_date(value: date) -> str:
    return value.strftime("%b %d, %Y").replace(" 0", " ")
