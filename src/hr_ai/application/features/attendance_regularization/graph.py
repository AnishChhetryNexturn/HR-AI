import re
from typing import Any

from langgraph.types import interrupt
from pydantic import ValidationError

from hr_ai.application.attendance import current_attendance_time
from hr_ai.application.attendance_regularization import (
    RegularizationConfirmation,
    RegularizationRangeConfirmation,
    prepare_correction,
    prepare_range,
)
from hr_ai.application.features.attendance_regularization.details import (
    collect_details,
    has_multiple_dates_or_times,
)
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.request_history import (
    is_status_follow_up,
    matches_status,
    requested_statuses,
    status_label,
)
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.errors import ConflictError, NotFoundError
from hr_ai.domain.ports.attendance_repo import (
    RegularizationHistoryRepository,
    RegularizationRepository,
)


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, Any]:
        repository = services.attendance_repo
        message = state["message"]
        if _is_history_question(message) or is_status_follow_up(message):
            return {
                "response": _regularization_history(
                    services, state["employee_id"], requested_statuses(message)
                ),
                "request_history": "attendance_regularization",
                "pending_action": "",
                "pending_regularization": {},
            }
        if not isinstance(repository, RegularizationRepository):
            return {"response": "No, I need a Zoho People connection to apply for regularization."}

        outcome = _collect_or_open_form(state, services)
        if "kind" not in outcome:
            return outcome
        payload = interrupt(outcome)
        cleared: dict[str, Any] = {"pending_action": "", "pending_regularization": {}}

        if not isinstance(payload, dict) or payload.get("approved") is not True:
            return {**cleared, "response": "No regularization request was submitted."}
        if payload.get("confirmed") is not True:
            return {**cleared, "response": "Preview and confirm your correction before submitting."}

        employee_id = state["employee_id"]
        try:
            now = current_attendance_time(services)
            if "window" in payload:
                batch = RegularizationRangeConfirmation.model_validate(payload)
                current = prepare_range(repository, employee_id, batch.window, batch.punches, now)
                expected = batch.expected
                window = batch.window
            else:
                single = RegularizationConfirmation.model_validate(payload)
                current = [prepare_correction(repository, employee_id, single.punch, now)]
                expected = [single.expected]
                window = None
            if current != expected:
                raise ConflictError("Attendance changed. Review and confirm a fresh preview.")
            result = repository.submit_regularization(employee_id, current, window=window)
        except ValidationError:
            return {
                **cleared,
                "response": "The correction details were invalid. Start a fresh preview.",
            }
        except (ConflictError, ValueError) as exc:
            return {**cleared, "response": str(exc)}
        except NotFoundError:
            return {
                **cleared,
                "response": "I couldn't access your attendance record. Please contact HR.",
            }
        return {
            **cleared,
            "response": (
                f"Regularization request **{result.request_id}** was submitted and verified. "
                f"Zoho People status is **{result.status}**."
            ),
        }

    return build_feature_subgraph(execute)


def _collect_or_open_form(state: GraphState, services: RuntimeServices) -> dict[str, Any]:
    message = state["message"].strip().casefold().rstrip(".!?")
    pending = state.get("pending_regularization", {})
    if pending and message in {"cancel", "never mind"}:
        return {
            "response": "I cleared your regularization draft.",
            "pending_action": "",
            "pending_regularization": {},
        }
    form: dict[str, Any] = {"kind": "regularization_confirmation"}
    intro = ""
    if not pending and message.startswith(("can you ", "could you ")):
        intro = "Yes, I can help you apply for regularization. "
        form["intro"] = intro + "Fill in the form below, preview your corrections, and confirm."

    if has_multiple_dates_or_times(message):
        return form
    details = collect_details(message, pending, current_attendance_time(services).date())
    if not details:
        return form
    if "worked_date" not in details:
        question = "Which date was the missed punch? You can say yesterday or enter YYYY-MM-DD."
    elif "reason" not in details:
        question = "Was it a missed check-in, a missed check-out, or both?"
    elif "ambiguous_time" in details:
        question = f"Did you mean {details['ambiguous_time']} AM or PM?"
    elif "time" not in details:
        punch = "check-in" if details["reason"].endswith("-in") else "check-out"
        question = f"What was your actual {punch} time on {details['worked_date']}?"
    else:
        form["draft"] = {
            "worked_date": details["worked_date"],
            "reason": details["reason"],
            "missing_time": details["time"][:5],
        }
        return form
    return {
        "response": intro + question,
        "pending_action": "attendance_regularization",
        "pending_regularization": details,
    }


def _is_history_question(message: str) -> bool:
    text = message.casefold()
    if not re.search(r"\bregulari[sz]ation\b", text):
        return False
    if re.search(r"\b(?:apply|submit|create|file)\b", text):
        return False
    return bool(
        re.search(r"\b(?:history|status)\b", text)
        or requested_statuses(text)
        or (
            re.search(r"\brequests?\b", text)
            and re.search(
                r"\b(?:show|list|check|view|see|find|previous|past|existing|submitted|applied)\b",
                text,
            )
        )
    )


def _regularization_history(services: RuntimeServices, employee_id: str, filters: set[str]) -> str:
    repository = services.attendance_repo
    if not isinstance(repository, RegularizationHistoryRepository):
        return "I need a Zoho People connection to look up your regularization requests."
    today = current_attendance_time(services).date()
    requests = repository.get_regularization_requests(
        employee_id, today.replace(month=1, day=1), today
    )
    requests = [item for item in requests if matches_status(item.status, filters)]
    if not requests:
        label = f"**{status_label(filters)}** " if filters else ""
        return f"I found no {label}regularization requests on record for you this calendar year."
    latest = sorted(requests, key=lambda item: max(item.corrections), reverse=True)[:10]
    lines = ["Here are your latest regularization requests this year.", ""]
    for request in latest:
        dates = sorted(request.corrections)
        summary = f"{dates[0]:%d %b %Y}"
        if len(dates) > 1:
            summary += f" to {dates[-1]:%d %b %Y} ({len(dates)} corrected days)"
        lines.append(f"- {summary} | **{request.status}** | Request **{request.request_id}**")
    return "\n".join(lines)
