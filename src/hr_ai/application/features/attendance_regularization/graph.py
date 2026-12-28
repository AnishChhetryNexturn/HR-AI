import re
from datetime import date, timedelta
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
from hr_ai.application.chat_text import (
    is_capability_question,
)
from hr_ai.application.features.attendance_regularization.details import (
    collect_details,
    collect_single_day_punches,
    confirms_both_missing,
    has_multiple_dates_or_times,
)
from hr_ai.application.features.leave_request.tools import parse_leave_date_mentions
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.request_history import (
    is_status_follow_up,
    matches_status,
    requested_statuses,
    status_label,
)
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.regularization import (
    AttendanceCorrection,
    MissingPunch,
    RegularizationRange,
)
from hr_ai.domain.errors import ConflictError, NotFoundError
from hr_ai.domain.ports.attendance_repo import (
    RegularizationHistoryRepository,
    RegularizationRepository,
)


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, Any]:
        repository = services.attendance_repo
        message = state["message"]
        decision = state.get("structured_operation", {})
        operation = decision.get("operation")
        if (
            operation == "regularization.history"
            or not operation
            and (_is_history_question(message) or is_status_follow_up(message))
        ):
            return {
                "response": _regularization_history(
                    services,
                    state["employee_id"],
                    set(decision.get("statuses", [])) or requested_statuses(message),
                ),
                "request_history": "attendance_regularization",
                "pending_action": "",
                "pending_regularization": {},
            }
        if not isinstance(repository, RegularizationRepository):
            return {"response": "No, I need a Zoho People connection to apply for regularization."}

        absent_dates = (
            state.get("absent_dates", []) if (operation == "regularization.from_absences") else []
        )
        if operation == "regularization.from_absences" and not absent_dates:
            return {"response": "Ask me to check your absences first so I can prefill those dates."}
        pending = state.get("pending_regularization", {})
        requested_dates = decision.get("dates", [])
        if not requested_dates and not pending and not absent_dates:
            parsed, invalid = parse_leave_date_mentions(message, services)
            if len(parsed) == 2 and re.search(
                r"\b(?:to|through|until)\s+(?:\d{1,2}\s+[a-z]{3}|"
                r"\d{4}-\d{2}-\d{2}|[a-z]{3,9}\s+\d{1,2}\b)",
                message,
                re.I,
            ):
                start, end = min(parsed), max(parsed)
                if (end - start).days >= 31:
                    return {"response": "Choose a regularization period of up to 31 days."}
                parsed = [
                    start + timedelta(days=offset) for offset in range((end - start).days + 1)
                ]
            if not invalid:
                requested_dates = [day.isoformat() for day in parsed]
        saved_dates = pending.get("batch_dates")
        batch_dates = absent_dates or (saved_dates.split(",") if saved_dates else requested_dates)
        batch_dates = sorted(set(batch_dates))
        if len(batch_dates) > 1:
            outcome = _collect_batch(state, services, batch_dates)
        elif absent_dates:
            first, last = (date.fromisoformat(day) for day in (absent_dates[0], absent_dates[-1]))
            if (last - first).days >= 31:
                return {"response": "Ask me to check up to 31 days at a time for regularization."}
            outcome: dict[str, Any] = {
                "kind": "regularization_confirmation",
                "absent_dates": absent_dates,
                "intro": (
                    "Enter the actual punch times for the dates you worked. "
                    "Preview and confirm your corrections before submitting."
                ),
            }
            if len(absent_dates) == 1:
                outcome["draft"] = {"worked_date": absent_dates[0]}
        else:
            outcome = _collect_or_open_form(state, services)
        if "kind" not in outcome:
            return outcome
        cleared: dict[str, Any] = {"pending_action": "", "pending_regularization": {}}
        draft = outcome.get("draft", {})
        preview = None
        batch_draft = outcome.get("batch_draft")
        batch_preview = None
        if batch_draft:
            window = RegularizationRange(
                period="Custom", start_date=batch_dates[0], end_date=batch_dates[-1]
            )
            try:
                punches = [
                    MissingPunch.model_validate({**batch_draft, "worked_date": day})
                    for day in batch_dates
                ]
                batch_preview = prepare_range(
                    repository,
                    state["employee_id"],
                    window,
                    punches,
                    current_attendance_time(services),
                )
            except (ConflictError, ValueError) as exc:
                return {**cleared, "response": str(exc)}
            outcome = {
                "kind": "regularization_preview_confirmation",
                "expected": [item.model_dump(mode="json") for item in batch_preview],
            }
        elif draft.get("missing_time"):
            try:
                chat_punch = MissingPunch.model_validate(draft)
                preview = prepare_correction(
                    repository, state["employee_id"], chat_punch, current_attendance_time(services)
                )
            except ValidationError:
                return {
                    **cleared,
                    "response": "The correction details are invalid. Check the date and times.",
                }
            except (ConflictError, ValueError) as exc:
                return {**cleared, "response": str(exc)}
            except NotFoundError:
                return {**cleared, "response": "I couldn't access your attendance record."}
            outcome = {
                "kind": "regularization_preview_confirmation",
                "expected": preview.model_dump(mode="json"),
            }
        payload = interrupt(outcome)

        if not isinstance(payload, dict) or payload.get("approved") is not True:
            return {**cleared, "response": "No regularization request was submitted."}
        if payload.get("confirmed") is not True:
            return {**cleared, "response": "Preview and confirm your correction before submitting."}

        employee_id = state["employee_id"]
        try:
            now = current_attendance_time(services)
            if batch_preview is not None:
                current = batch_preview
                if payload.get("expected") != [item.model_dump(mode="json") for item in current]:
                    raise ConflictError("Attendance changed. Review and confirm a fresh preview.")
                expected = current
            elif preview is not None:
                current = [preview]
                expected = [AttendanceCorrection.model_validate(payload.get("expected"))]
                window = None
            elif "window" in payload:
                batch = RegularizationRangeConfirmation.model_validate(payload)
                allowed_dates = batch_dates if len(batch_dates) > 1 else absent_dates
                if allowed_dates and any(
                    punch.worked_date.isoformat() not in allowed_dates for punch in batch.punches
                ):
                    raise ConflictError("Choose only the dates in your request.")
                current = prepare_range(repository, employee_id, batch.window, batch.punches, now)
                expected = batch.expected
                window = batch.window
            else:
                single = RegularizationConfirmation.model_validate(payload)
                allowed_dates = batch_dates if len(batch_dates) > 1 else absent_dates
                if allowed_dates and single.punch.worked_date.isoformat() not in allowed_dates:
                    raise ConflictError("Choose only the dates in your request.")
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
            "leave_conflict_ids": [],
            "last_submitted_request": {"service": "regularization", "id": result.request_id},
            "response": (
                f"Regularization request **{result.request_id}** was submitted and verified. "
                f"Zoho People status is **{result.status}**."
            ),
        }

    return build_feature_subgraph(execute)


def _collect_batch(
    state: GraphState, services: RuntimeServices, dates: list[str]
) -> dict[str, Any]:
    today = current_attendance_time(services).date()
    start, end = date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])
    cleared = {"pending_action": "", "pending_regularization": {}}
    if end > today or (end - start).days >= 31:
        return {**cleared, "response": "Choose today or past worked dates within a 31-day period."}
    message = state["message"].strip().casefold().rstrip(".!?")
    if message in {"cancel", "never mind"}:
        return {**cleared, "response": "I cleared your regularization draft."}
    decision = state.get("structured_operation", {})
    details = {**state.get("pending_regularization", {}), "batch_dates": ",".join(dates)}
    same_times = decision.get("same_times")
    if same_times is False or message in {"no", "different", "different times"}:
        return {
            "kind": "regularization_confirmation",
            "absent_dates": dates,
            "intro": "Enter the actual check-in and check-out times for each worked date.",
        }
    shared = same_times is True or message in {"yes", "same", "same times"}
    if shared:
        details["batch_shared"] = "yes"
    if details.get("batch_shared") == "yes":
        supplied = collect_details(message, {}, today)
        labelled = collect_single_day_punches(message, {}, today) or {}
        if supplied.get("reason"):
            details["reason"] = supplied["reason"]
        if labelled.get("time"):
            details["missing_time"] = labelled["time"]
        if labelled.get("check_out_time"):
            details["check_out_time"] = labelled["check_out_time"]
        if supplied.get("time") and not labelled:
            remaining = [key for key in ("missing_time", "check_out_time") if not details.get(key)]
            if len(remaining) == 1:
                details[remaining[0]] = supplied["time"]
        for key in ("missing_time", "check_out_time", "reason"):
            if decision.get(key):
                details[key] = decision[key]
        if all(details.get(key) for key in ("missing_time", "check_out_time", "reason")):
            return {
                "kind": "regularization_confirmation",
                "batch_draft": {
                    key: details[key] for key in ("missing_time", "check_out_time", "reason")
                },
            }
        awaiting = "batch_punch_details"
        missing = [
            label
            for key, label in (
                ("missing_time", "check-in time"),
                ("check_out_time", "check-out time"),
                ("reason", "reason (forgot to check in or forgot to check out)"),
            )
            if not details.get(key)
        ]
        question = "For all selected dates, what was the " + " and ".join(missing) + "?"
    else:
        awaiting = "batch_times_mode"
        question = (
            f"Did all **{len(dates)}** selected dates (**{start:%d %b}–{end:%d %b %Y}**) "
            "have the same check-in and check-out times?"
        )
    return {
        "response": question,
        "awaiting_detail": awaiting,
        "pending_action": "attendance_regularization",
        "pending_regularization": details,
    }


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
    if not pending and is_capability_question(message):
        intro = "Yes, I can help you apply for regularization. "
        form["intro"] = intro + "Fill in the form below, preview your corrections, and confirm."

    both_missing = pending and confirms_both_missing(message)
    operation = state.get("structured_operation", {})
    today = current_attendance_time(services).date()
    supplied_punches = collect_single_day_punches(message, pending, today)
    if supplied_punches is None and not both_missing and has_multiple_dates_or_times(message):
        return form
    collecting_checkout = state.get("awaiting_detail") in {"checkout_time", "checkout_meridiem"}
    if supplied_punches is not None:
        details = supplied_punches
        dates, invalid = parse_leave_date_mentions(message, services)
        if len(dates) == 1 and not invalid:
            details["worked_date"] = dates[0].isoformat()
    elif collecting_checkout:
        ambiguous = pending.get("checkout_ambiguous_time")
        checkout = collect_details(
            message, {"ambiguous_time": ambiguous} if ambiguous else {}, today
        )
        details = pending.copy()
        if "time" in checkout:
            details["check_out_time"] = checkout["time"]
            details.pop("checkout_ambiguous_time", None)
        elif "ambiguous_time" in checkout:
            details["checkout_ambiguous_time"] = checkout["ambiguous_time"]
    else:
        details = collect_details(message, pending, today)
    if both_missing:
        details = {
            "reason": "Forgot to check-in",
            "both_missing": "yes",
        }
        if "worked_date" in pending:
            details["worked_date"] = pending["worked_date"]
    elif (
        operation.get("operation") == "regularization.apply"
        and not collecting_checkout
        and supplied_punches is None
    ):
        proposed_date = operation.get("worked_date")
        if pending.get("worked_date") and proposed_date and proposed_date != pending["worked_date"]:
            details = collect_details(message, {}, today)
        for key in ("worked_date", "reason"):
            if key in operation:
                details[key] = operation[key]
    if not details:
        return form
    if "worked_date" not in details:
        awaiting = "punch_date"
        question = "Which date was the missed punch? You can say yesterday or enter YYYY-MM-DD."
    elif "reason" not in details:
        awaiting = "punch_reason"
        question = "Was it a missed check-in, a missed check-out, or both?"
    elif "ambiguous_time" in details:
        awaiting = "punch_meridiem"
        question = f"Did you mean {details['ambiguous_time']} AM or PM?"
    elif "time" not in details:
        punch = "check-in" if details["reason"].endswith("-in") else "check-out"
        awaiting = "punch_time"
        question = f"What was your actual {punch} time on {details['worked_date']}?"
    elif "checkout_ambiguous_time" in details:
        awaiting = "checkout_meridiem"
        question = f"Was your check-out at {details['checkout_ambiguous_time']} AM or PM?"
    elif collecting_checkout and "check_out_time" not in details:
        awaiting = "checkout_time"
        question = f"What was your actual check-out time on {details['worked_date']}?"
    elif details["reason"] == "Forgot to check-out" and _both_punches_missing(
        services, state["employee_id"], details["worked_date"]
    ):
        details["check_out_time"] = details.pop("time")
        details["reason"] = "Forgot to check-in"
        awaiting = "punch_time"
        question = (
            f"Zoho shows no punches for {details['worked_date']}. "
            f"I have your check-out at **{details['check_out_time'][:5]}**. "
            "What time did you check in? I'll use both times to prepare your preview."
        )
    elif (
        details["reason"] == "Forgot to check-in"
        and "check_out_time" not in details
        and (
            details.get("both_missing")
            or _both_punches_missing(services, state["employee_id"], details["worked_date"])
        )
    ):
        awaiting = "checkout_time"
        question = (
            "Both punches need to be included. "
            if details.get("both_missing")
            else f"There's no check-out recorded for {details['worked_date']}. "
        ) + (f"I have your check-in at **{details['time'][:5]}**. What time did you check out?")
    else:
        form["draft"] = {
            "worked_date": details["worked_date"],
            "reason": details["reason"],
            "missing_time": details["time"][:5],
            **(
                {"check_out_time": details["check_out_time"][:5]}
                if "check_out_time" in details
                else {}
            ),
        }
        return form
    return {
        "response": intro + question,
        "awaiting_detail": awaiting,
        "pending_action": "attendance_regularization",
        "pending_regularization": details,
    }


def _both_punches_missing(services: RuntimeServices, employee_id: str, worked_date: str) -> bool:
    try:
        day = date.fromisoformat(worked_date)
        entries = services.attendance_repo.get_entries(employee_id, day, day)
    except (ValueError, NotFoundError, RuntimeError):
        return False  # The normal preview will validate the date and attendance response.
    return not entries or (
        len(entries) == 1
        and entries[0].attendance_date == day
        and entries[0].check_in is None
        and entries[0].check_out is None
    )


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
    latest = sorted(requests, key=lambda item: max(item.corrections), reverse=True)
    lines = ["Here are your regularization requests this year.", ""]
    for request in latest:
        dates = sorted(request.corrections)
        summary = f"{dates[0]:%d %b %Y}"
        if len(dates) > 1:
            summary += f" to {dates[-1]:%d %b %Y} ({len(dates)} corrected days)"
        lines.append(f"- {summary} | **{request.status}** | Request **{request.request_id}**")
    return "\n".join(lines)
