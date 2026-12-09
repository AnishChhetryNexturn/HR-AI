import re
from calendar import month_name
from datetime import date, timedelta

from hr_ai.application.graph.state import GraphState
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.errors import IntegrationError, NotFoundError
from hr_ai.domain.ports.attendance_repo import AttendanceAbsenceRepository

_MONTHS = {name.lower(): index for index, name in enumerate(month_name) if name}
_PAYROLL_MONTH = re.compile(
    rf"\b(?:for\s+|in\s+|during\s+)?({'|'.join(_MONTHS)})"
    r"(?:\s+(\d{4}))?(?=\s+(?:payroll|cycle)\b|[?.!]*\s*$)",
    re.IGNORECASE,
)


def asks_about_loss_of_pay(message: str) -> bool:
    return bool(re.search(r"\b(?:LOP|loss[\s-]+of[\s-]+pay)\b", message, re.IGNORECASE))


def lookup_loss_of_pay(
    state: GraphState, services: RuntimeServices, today: date
) -> dict[str, str | list[str]]:
    message = state["message"]
    operation = state.get("structured_operation", {})
    requested = operation.get("payroll_month")
    named_month = _PAYROLL_MONTH.search(message)
    week = re.search(r"\b(this|current|last|previous) week\b", message, re.I)
    try:
        range_start, range_end = operation.get("start_date"), operation.get("end_date")
        if range_start or range_end:
            if not range_start or not range_end:
                return {"response": "Which start and end dates should I check?", "absent_dates": []}
            span = date.fromisoformat(range_start), date.fromisoformat(range_end)
        elif week:
            offset = 7 if week[1].lower() in {"last", "previous"} else 0
            monday = today - timedelta(days=today.weekday() + offset)
            span = monday, monday + timedelta(days=6)
        else:
            span = None
        if span and (span[0] > span[1] or (span[1] - span[0]).days > 365):
            return {
                "response": "Choose an ordered date range of up to 366 days.",
                "absent_dates": [],
            }
        if span:
            reference = min(span[1], today) if span[0] <= today else span[1]
            payroll = _payroll_month_for_day(reference)
        elif named_month:
            payroll = date(
                int(named_month[2]) if named_month[2] else today.year,
                _MONTHS[named_month[1].lower()],
                1,
            )
        elif requested:
            payroll = date.fromisoformat(requested).replace(day=1)
        else:
            payroll = _payroll_month_for_day(today)
            if re.search(r"\b(?:last|previous) (?:payroll|cycle|month)\b", message, re.I):
                payroll = (payroll - timedelta(days=1)).replace(day=1)
        start = (payroll - timedelta(days=1)).replace(day=25)
    except (ValueError, OverflowError):
        return {"response": "Which payroll month and year should I check?", "absent_dates": []}

    end = payroll.replace(day=24)
    lookup_start, lookup_end = span or (start, end)
    cutoff = payroll.replace(day=26)
    note = (
        "Regularize attendance and leave and obtain manager approval by "
        f"**{cutoff:%d %b %Y}, 11:59 PM**. Approvals from the 27th count as LOP for this cycle "
        "and may be corrected in the next cycle if eligible."
    )
    header = f"**{payroll:%B %Y} payroll** · Attendance cycle **{start:%d %b}–{end:%d %b}**."
    absent: list[date] = []
    if lookup_start > today:
        summary = "The requested dates are in the future."
    else:
        repository = services.attendance_repo
        through = min(today, lookup_end)
        try:
            if not isinstance(repository, AttendanceAbsenceRepository):
                raise IntegrationError("Zoho attendance lookup unavailable")
            absent = repository.get_absent_dates(state["employee_id"], lookup_start, through)
        except (IntegrationError, NotFoundError, RuntimeError):
            summary = "I couldn’t load the attendance report from Zoho People."
        else:
            summary = (
                f"Zoho marked **{len(absent)}** day(s) absent "
                f"from **{lookup_start:%d %b %Y}** through **{through:%d %b %Y}**."
            )
            if absent:
                summary += " " + ", ".join(day.strftime("%d %b") for day in absent) + "."
            summary += " These are attendance records. Payroll confirms any deduction."
    return {
        "response": f"{header}\n\n{summary}\n\n{note}",
        "absent_dates": [day.isoformat() for day in absent],
    }


def _payroll_month_for_day(day: date) -> date:
    return (day + timedelta(days=7)).replace(day=1) if day.day >= 25 else day.replace(day=1)
