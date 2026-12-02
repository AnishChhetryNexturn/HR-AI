import re
from calendar import monthrange
from datetime import date, timedelta

from hr_ai.application.features.leave_request.tools import parse_leave_date_mentions
from hr_ai.application.graph.state import GraphState
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.errors import IntegrationError, NotFoundError
from hr_ai.domain.ports.attendance_repo import AttendanceAbsenceRepository

_MONTH = re.compile(
    r"\b(?:in|for|during) (January|February|March|April|May|June|July|August|"
    r"September|October|November|December)(?: (\d{4}))?\b",
    re.I,
)


def asks_for_absences(message: str) -> bool:
    return bool(
        re.search(r"\b(?:absent|absences?)\b", message, re.I)
        or (
            re.search(r"\bregulari[sz]ation\b", message, re.I)
            and re.search(r"\b(?:how many days|which days|which dates)\b", message, re.I)
        )
    )


def lookup_absences(
    state: GraphState, services: RuntimeServices, today: date
) -> dict[str, str | list[str]]:
    empty: dict[str, str | list[str]] = {"absent_dates": []}
    repository = services.attendance_repo
    if not isinstance(repository, AttendanceAbsenceRepository):
        return {**empty, "response": "I need a Zoho People connection to look up absent dates."}
    message = state["message"]
    operation = state.get("structured_operation", {})
    dates, invalid = parse_leave_date_mentions(message, services)
    period = re.search(r"\b(last|this) (week|month)\b", message, re.I)
    month = _MONTH.search(message)
    if invalid:
        return {**empty, "response": "Enter a valid start and end date to check your absences."}
    if dates:
        start, end = dates[0], dates[-1]
    elif period:
        previous, unit = (part.lower() for part in period.groups())
        if unit == "week":
            start = today - timedelta(days=today.weekday() + (7 if previous == "last" else 0))
            end = start + timedelta(days=6)
        else:
            start = today.replace(day=1)
            if previous == "last":
                start = (start - timedelta(days=1)).replace(day=1)
            end = start.replace(day=monthrange(start.year, start.month)[1])
    elif month:
        months = [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ]
        year = int(month[2]) if month[2] else today.year
        month_number = months.index(month[1].lower()) + 1
        if year == 0:
            return {**empty, "response": "Enter a valid year for the month you want to check."}
        start = date(year, month_number, 1)
        end = start.replace(day=monthrange(year, month_number)[1])
    elif operation.get("start_date") and operation.get("end_date"):
        start = date.fromisoformat(operation["start_date"])
        end = date.fromisoformat(operation["end_date"])
    else:
        return {**empty, "response": "Which week, month, or date range should I check?"}
    if end < start or (end - start).days > 365:
        return {**empty, "response": "Choose an ordered date range of up to 366 days."}
    end = min(end, today)
    if start > end:
        return {**empty, "response": "That date range is in the future."}
    try:
        absent = repository.get_absent_dates(state["employee_id"], start, end)
    except (IntegrationError, NotFoundError, RuntimeError):
        return {**empty, "response": "I couldn't load the attendance report from Zoho People."}
    formatted = ", ".join(day.isoformat() for day in absent)
    response = f"Zoho marked **{len(absent)}** day(s) absent from **{start}** to **{end}**."
    if absent:
        response += f"\n\n**Absent dates**\n{formatted}"
        response += (
            "\n\nIf you worked on those dates, ask me to prepare regularization for those days."
        )
    return {"response": response, "absent_dates": [day.isoformat() for day in absent]}
