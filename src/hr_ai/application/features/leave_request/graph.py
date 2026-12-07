import re
from datetime import date
from typing import Any

from langgraph.types import interrupt

from hr_ai.application.chat_text import is_capability_question
from hr_ai.application.features.leave_request.tools import (
    OptionalHolidayDateError,
    _organization_today,
    build_structured_leave_draft,
    normalize_leave_type,
    parse_expected_leave_reply,
    parse_leave_date_mentions,
    parse_leave_draft,
    prepare_leave_request,
    submit_leave_request,
)
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices
from hr_ai.application.structured_chat import LeaveApplication
from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.domain.entities.leave import LeaveDay, LeaveRequest
from hr_ai.domain.errors import (
    ConflictError,
    IntegrationError,
    NotFoundError,
    ValidationError,
)


def _leave_provider_failure(stage: str, error: IntegrationError) -> dict[str, Any]:
    if stage == "prepare":
        response = (
            "Zoho People couldn't verify your leave details. "
            "No leave was submitted. Try again or check the dates in Zoho People."
        )
    elif error.status_code in {400, 401, 403, 409, 422}:
        response = (
            "Zoho People rejected the leave submission or its verification. "
            "Check the request in Zoho People before trying again."
        )
    else:
        response = (
            "I couldn't verify whether Zoho People saved the leave request. "
            "Check your leave requests in Zoho People before trying again."
        )
    return {
        "response": response,
        "pending_action": "",
        "pending_leave_message": "",
        "awaiting_detail": "",
        "structured_leave_draft": {},
    }


_CANCELLABLE_STATUSES = {
    "pending",
    "approved",
    "submitted",
    "pending_approval",
    "awaiting_approval",
}


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, Any]:
        prior_message = state.get("pending_leave_message", "")
        combined_message = f"{prior_message} {state['message']}".strip()
        operation = state.get("structured_operation", {})
        if (
            state.get("pending_action") == "leave_cancel"
            or operation.get("operation") == "leave.cancel"
            or _is_cancel_request(state["message"])
        ):
            return _handle_leave_cancellation(services, state, combined_message)

        details = (
            state.get("structured_leave_draft", {})
            if state.get("pending_action") == "leave_request"
            else {}
        )
        awaiting = state.get("awaiting_detail", "")
        reply = (
            parse_expected_leave_reply(state["message"], awaiting, services)
            if prior_message
            else {}
        )
        if operation.get("operation") == "leave.apply" or details:
            if operation.get("operation") == "leave.apply":
                details = {**details, **operation}
            if not details.get("dates"):
                dates, invalid = parse_leave_date_mentions(combined_message, services)
                if dates and not invalid and len(dates) <= 31:
                    details = {**details, "dates": [day.isoformat() for day in dates]}
            if reply:
                details = {**details, **reply}
            elif "leave_type" in details:
                details = {
                    **details,
                    "leave_type": normalize_leave_type(details["leave_type"], services),
                }
            structured = LeaveApplication.model_validate(details)
            draft = build_structured_leave_draft(structured, services)
        else:
            if leave_type := reply.get("leave_type"):
                combined_message += f" {_leave_name(services, str(leave_type))}"
            draft = parse_leave_draft(combined_message, services)
        if draft.clarification:
            clarification = draft.clarification
            if services.settings.adapters.get("leave_repo") == "zoho_people":
                clarification = clarification.partition(" Choose from ")[0]
            intro = (
                "Yes, I can help you apply for leave. I'll ask you to confirm before submitting. "
                if not prior_message and is_capability_question(state["message"])
                else ""
            )
            if details.get("dates") and not prior_message:
                formatted_dates = ", ".join(
                    _format_date(date.fromisoformat(day)) for day in details["dates"]
                )
                intro += f"I read your requested date(s) as **{formatted_dates}**. "
            invalid_date = draft.clarification.startswith("I couldn't read")
            return {
                "response": intro + clarification,
                "pending_action": "" if invalid_date else "leave_request",
                "awaiting_detail": "" if invalid_date else draft.awaiting,
                "pending_leave_message": "" if invalid_date else combined_message,
                "structured_leave_draft": {} if invalid_date else details,
            }

        try:
            prepared, balance = prepare_leave_request(
                services,
                state["employee_id"],
                draft.leave_type or "",
                draft.days,
            )
        except OptionalHolidayDateError as exc:
            return {
                "response": str(exc),
                "pending_action": "leave_request",
                "awaiting_detail": "leave_dates",
                "pending_leave_message": "Apply for optional holiday",
                "structured_leave_draft": {
                    "operation": "leave.apply",
                    "leave_type": "optional_holiday",
                    "duration": draft.days[0].duration.value,
                    "session": draft.days[0].session.value if draft.days[0].session else None,
                },
            }
        except IntegrationError as exc:
            return _leave_provider_failure("prepare", exc)
        except (ConflictError, ValueError) as exc:
            return {
                "response": str(exc),
                "pending_action": "",
                "pending_leave_message": "",
            }
        except NotFoundError:
            alternatives = []
            for category in services.leave_rules.leave_categories:
                if category == draft.leave_type:
                    continue
                try:
                    services.leave_repo.get_balance(state["employee_id"], category)
                except NotFoundError:
                    continue
                except (IntegrationError, RuntimeError):
                    break
                alternatives.append(_leave_name(services, category))
            if not alternatives:
                return {
                    "response": "That leave type isn't available in your Zoho account.",
                    "pending_action": "",
                    "pending_leave_message": "",
                    "structured_leave_draft": {},
                }
            return {
                "response": f"**{_leave_name(services, draft.leave_type or '')}** isn't available "
                f"in your Zoho account. Which type should I use for the same dates? "
                f"Choose from {', '.join(alternatives)}.",
                "pending_action": "leave_request",
                "awaiting_detail": "leave_type",
                "pending_leave_message": combined_message,
                "structured_leave_draft": {
                    **details,
                    "operation": "leave.apply",
                    "leave_type": None,
                    "dates": [day.leave_date.isoformat() for day in draft.days],
                    "duration": draft.days[0].duration.value,
                    "session": draft.days[0].session.value if draft.days[0].session else None,
                },
            }

        expected_days = [_serialize_day(day) for day in prepared.days]
        leave_name = _leave_name(services, prepared.leave_type)
        confirmation = interrupt(
            {
                "kind": "leave_request_confirmation",
                **(
                    {"intro": "Yes, I can help you apply for leave. Review the details below."}
                    if not prior_message and is_capability_question(state["message"])
                    else {}
                ),
                "leave_type": leave_name,
                "start_date": prepared.start_date.isoformat(),
                "end_date": prepared.end_date.isoformat(),
                "requested_days": prepared.requested_days,
                "available_days": balance.available_days,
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
                    "The leave request changed. Please review the dates and start "
                    "the request again."
                ),
                "pending_action": "",
                "pending_leave_message": "",
            }

        try:
            submitted = submit_leave_request(services, prepared)
        except ValidationError as exc:
            return {
                "response": str(exc),
                "pending_action": "",
                "pending_leave_message": "",
                "awaiting_detail": "",
                "structured_leave_draft": {},
            }
        except IntegrationError as exc:
            return _leave_provider_failure("submit_or_verify", exc)
        except ConflictError as exc:
            return {
                "response": str(exc),
                "pending_action": "",
                "pending_leave_message": "",
            }
        return {
            "response": _submission_message(submitted, leave_name),
            "leave_conflict_ids": [],
            **(
                {"last_submitted_request": {"service": "leave", "id": submitted.request_id}}
                if submitted.request_id
                else {}
            ),
            "pending_action": "",
            "pending_leave_message": "",
        }

    return build_feature_subgraph(execute)


def _handle_leave_cancellation(
    services: RuntimeServices,
    state: GraphState,
    message: str,
) -> dict[str, Any]:
    if state.get("pending_action") == "leave_cancel" and _is_decline(state["message"]):
        return {
            "response": "No leave request was cancelled.",
            "pending_action": "",
            "pending_leave_message": "",
        }

    today = _organization_today(services)
    requests = services.leave_repo.get_requests(state["employee_id"])
    cancellable = [
        request
        for request in requests
        if request.start_date > today
        and _normalized_status(request.status) in _CANCELLABLE_STATUSES
        and request.request_id
    ]
    if not cancellable:
        return {
            "response": "I couldn't find any future leave requests that can be cancelled.",
            "pending_action": "",
            "pending_leave_message": "",
        }

    reference = _requested_reference(message, cancellable)
    dates, invalid_date = parse_leave_date_mentions(message, services)
    if invalid_date:
        return {
            "response": (
                "I couldn't read that date. Please use YYYY-MM-DD or provide the request reference."
            ),
            "pending_action": "leave_cancel",
            "pending_leave_message": state.get("pending_leave_message", message),
        }

    selected = cancellable
    has_selector = reference is not None or bool(dates) or _has_reference_selector(message)
    if reference is not None:
        selected = [request for request in cancellable if request.request_id == reference]
    elif dates:
        selected = [
            request
            for request in cancellable
            if any(
                request.start_date <= requested_date <= request.end_date for requested_date in dates
            )
        ]
    elif _has_reference_selector(message):
        selected = []

    if has_selector and len(selected) != 1:
        if state.get("pending_action") == "leave_cancel":
            response = "I couldn't match that to one cancellable request. " + _cancellation_options(
                services, cancellable
            )
            return {
                "response": response,
                "pending_action": "leave_cancel",
                "pending_leave_message": state.get("pending_leave_message", message),
            }
        return {
            "response": "I couldn't find one future request matching that reference or date. "
            + _cancellation_options(services, cancellable),
            "pending_action": "leave_cancel",
            "pending_leave_message": state.get("pending_leave_message", message),
        }
    if not has_selector and len(selected) != 1:
        return {
            "response": _cancellation_options(services, cancellable),
            "pending_action": "leave_cancel",
            "pending_leave_message": state.get("pending_leave_message", message),
        }

    request = selected[0]
    confirmation = interrupt(
        {
            "kind": "leave_cancel_confirmation",
            "request_id": request.request_id,
            "leave_type": _leave_name(services, request.leave_type),
            "start_date": request.start_date.isoformat(),
            "end_date": request.end_date.isoformat(),
            "requested_days": request.requested_days,
            "status": request.status,
            "reason_required": True,
        }
    )
    approved = confirmation is True or (
        isinstance(confirmation, dict) and confirmation.get("approved") is True
    )
    if not approved:
        return {
            "response": "No leave request was cancelled.",
            "pending_action": "",
            "pending_leave_message": "",
        }
    reason = confirmation.get("reason") if isinstance(confirmation, dict) else None
    if not isinstance(reason, str) or not reason.strip():
        return {
            "response": "Enter a reason for cancellation before confirming.",
            "pending_action": "",
            "pending_leave_message": "",
        }
    if request.start_date <= _organization_today(services):
        return {
            "response": (
                "This leave request is no longer in the future, so it wasn't cancelled. "
                "Please contact HR if you need help."
            ),
            "pending_action": "",
            "pending_leave_message": "",
        }

    try:
        cancelled = services.leave_repo.cancel_request(
            state["employee_id"],
            request.request_id or "",
            reason=reason.strip(),
        )
    except ConflictError:
        return {
            "response": (
                "This leave request can no longer be cancelled. Check your leave requests "
                "or contact HR."
            ),
            "pending_action": "",
            "pending_leave_message": "",
        }
    except NotFoundError:
        return {
            "response": (
                "I couldn't find that leave request in your account. No cancellation was made."
            ),
            "pending_action": "",
            "pending_leave_message": "",
        }

    cancellation_pending = _normalized_status(cancelled.status) == "cancel_pending"
    services.auditor.record(
        AuditEvent(
            employee_id=state["employee_id"],
            action=(
                "leave_cancellation_requested"
                if cancellation_pending
                else "leave_request_cancelled"
            ),
            details={
                "request_id": cancelled.request_id,
                "leave_type": cancelled.leave_type,
                "start_date": cancelled.start_date.isoformat(),
                "end_date": cancelled.end_date.isoformat(),
            },
        )
    )
    reference_text = f" Reference: {cancelled.request_id}." if cancelled.request_id else ""
    result_text = (
        "was submitted for cancellation approval." if cancellation_pending else "was cancelled."
    )
    return {
        "response": (
            f"Your {_leave_name(services, cancelled.leave_type)} request for "
            f"{_format_date(cancelled.start_date)} to {_format_date(cancelled.end_date)} "
            f"{result_text}{reference_text}"
        ),
        "pending_action": "",
        "pending_leave_message": "",
    }


def _is_cancel_request(message: str) -> bool:
    return bool(
        re.search(r"\b(?:cancel|withdraw|revoke)\b.{0,40}\b(?:leave|request)\b", message, re.I)
        or re.search(r"\b(?:leave|request)\b.{0,40}\b(?:cancel|withdraw|revoke)\b", message, re.I)
    )


def _is_decline(message: str) -> bool:
    return message.strip().casefold() in {"no", "no thanks", "never mind", "nevermind"}


def _normalized_status(status: str | None) -> str:
    return "_".join(status.casefold().replace("-", " ").split()) if status else ""


def _requested_reference(message: str, requests: list[LeaveRequest]) -> str | None:
    matches = [
        request.request_id
        for request in requests
        if request.request_id
        and re.search(rf"(?<![\w-]){re.escape(request.request_id)}(?![\w-])", message, re.I)
    ]
    return matches[0] if len(matches) == 1 else None


def _has_reference_selector(message: str) -> bool:
    return bool(
        re.search(r"\b(?:reference|request(?:\s+id)?|id)\s*[:#]?\s*[\w-]+\b", message, re.I)
        or re.search(
            r"\b(?:cancel|withdraw|revoke)\s+(?:my\s+)?leave(?:\s+request)?\s+[#:]?"
            r"\s*(?:\d+|mock-\d+)\b",
            message,
            re.I,
        )
        or re.fullmatch(r"\s*\d+\s*", message)
    )


def _cancellation_options(
    services: RuntimeServices,
    requests: list[LeaveRequest],
) -> str:
    lines = ["I found multiple future leave requests. Which one should I cancel?"]
    for request in requests:
        leave_name = _leave_name(services, request.leave_type)
        lines.append(
            f"- Reference {request.request_id}: {leave_name}, "
            f"{_format_date(request.start_date)} to {_format_date(request.end_date)} "
            f"({request.requested_days:g} day(s))"
        )
    lines.append("Reply with a reference or a date. I won't cancel anything until you confirm.")
    return "\n".join(lines)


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
