import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from hr_ai.application.runtime import RuntimeServices
from hr_ai.application.structured_chat import LeaveApplication
from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.domain.entities.leave import (
    HalfDaySession,
    LeaveBalance,
    LeaveDay,
    LeaveDuration,
    LeaveRequest,
)
from hr_ai.domain.errors import (
    ConflictError,
    IntegrationError,
    RequestRejectedError,
    ValidationError,
)
from hr_ai.domain.services.leave_calendar import leave_day_count

if TYPE_CHECKING:
    from hr_ai.domain.entities.holiday import Holiday

_DATE_PATTERN = re.compile(
    r"\b(?:"
    r"\d{4}-\d{1,2}-\d{1,2}"
    r"|\d{1,2}[/-]\d{1,2}[/-]\d{4}"
    r"|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?"
    r"|\d{1,2}\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"(?:\s+\d{4})?"
    r"|\d{1,2}(?:st|nd|rd|th)\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|"
    r"may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)(?:,?\s+\d{4})?"
    r")\b",
    re.IGNORECASE,
)
_MONTH_RANGE_PATTERN = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?\s*(?:to|through|till|[-â€“â€”])\s*"
    r"(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b",
    re.IGNORECASE,
)
_DAY_MONTH_RANGE_PATTERN = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:to|through|till|[-â€“â€”])\s*"
    r"(\d{1,2})(?:st|nd|rd|th)?\s+"
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"(?:,?\s+(\d{4}))?\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LeaveDraft:
    """Parsed details needed to prepare a leave request."""

    leave_type: str | None
    days: list[LeaveDay]
    clarification: str | None = None
    awaiting: str = ""


def parse_leave_draft(message: str, services: RuntimeServices) -> LeaveDraft:
    """Parse common leave types, explicit dates, and half-day sessions from a chat turn."""
    leave_type = _parse_leave_type(message, services)
    date_values, invalid_date = _parse_dates(message, services)
    if invalid_date:
        return LeaveDraft(
            leave_type,
            [],
            "I couldn't read one of those dates. Please use YYYY-MM-DD, for example 2026-12-01.",
        )
    if leave_type is None:
        if not date_values:
            return LeaveDraft(
                None,
                [],
                f"Which leave type and date(s) would you like? Choose from "
                f"{_leave_type_options(services)}.",
                "leave_type_or_dates",
            )
        return LeaveDraft(
            None,
            [],
            f"Which leave type would you like? Choose from {_leave_type_options(services)}.",
            "leave_type",
        )
    if not date_values:
        return LeaveDraft(
            leave_type,
            [],
            "What date or date range should I request? You can use YYYY-MM-DD, for example "
            "2026-12-01 to 2026-12-03.",
            "leave_dates",
        )

    half_day = re.search(
        r"\b(?:half[\s-]+day|first half|second half|morning|afternoon)\b",
        message,
        re.IGNORECASE,
    )
    session: HalfDaySession | None = None
    if half_day:
        if re.search(r"\b(first half|morning)\b", message, re.IGNORECASE):
            session = HalfDaySession.FIRST_HALF
        elif re.search(r"\b(second half|afternoon)\b", message, re.IGNORECASE):
            session = HalfDaySession.SECOND_HALF
        if session is None:
            return LeaveDraft(
                leave_type,
                [],
                "Is that a first-half (morning) or second-half (afternoon) leave?",
                "leave_session",
            )

    duration = LeaveDuration.HALF_DAY if half_day else LeaveDuration.FULL_DAY
    return LeaveDraft(
        leave_type,
        [LeaveDay(leave_date=value, duration=duration, session=session) for value in date_values],
    )


def build_structured_leave_draft(
    details: LeaveApplication, services: RuntimeServices
) -> LeaveDraft:
    leave_type = details.leave_type
    category = normalize_leave_type(leave_type, services)
    dates = sorted(set(details.dates))
    if not category and not dates:
        return LeaveDraft(
            None,
            [],
            "Which leave type and date(s) would you like? Choose from "
            f"{_leave_type_options(services)}.",
            "leave_type_or_dates",
        )
    if not category:
        return LeaveDraft(
            None,
            [],
            f"Which leave type would you like? Choose from {_leave_type_options(services)}.",
            "leave_type",
        )
    if not dates:
        return LeaveDraft(category, [], "What date or date range should I request?", "leave_dates")
    if details.duration == LeaveDuration.HALF_DAY and details.session is None:
        return LeaveDraft(
            category,
            [],
            "Is that a first-half (morning) or second-half (afternoon) leave?",
            "leave_session",
        )
    duration = details.duration or (
        LeaveDuration.HALF_DAY if details.session else LeaveDuration.FULL_DAY
    )
    return LeaveDraft(
        category,
        [
            LeaveDay(
                leave_date=day,
                duration=duration,
                session=details.session if duration == LeaveDuration.HALF_DAY else None,
            )
            for day in dates
        ],
    )


def parse_expected_leave_reply(
    message: str, awaiting: str, services: RuntimeServices
) -> dict[str, str | list[str]]:
    """Read a short answer to the specific question in the current leave draft."""
    text = re.sub(r"[-_]", " ", message.strip().casefold().rstrip(".!?"))
    text = re.sub(r"\s+please$", "", text)
    if awaiting in {"leave_type", "leave_type_or_dates"} and (
        category := normalize_leave_type(text, services)
    ):
        return {"leave_type": category}
    if awaiting == "leave_session":
        if text in {"first half", "morning", "first"}:
            return {"duration": "half_day", "session": "first_half"}
        if text in {"second half", "afternoon", "second"}:
            return {"duration": "half_day", "session": "second_half"}
    if awaiting in {"leave_dates", "leave_type_or_dates"} and len(text.split()) <= 12:
        remaining = message.casefold()
        for pattern in (_MONTH_RANGE_PATTERN, _DAY_MONTH_RANGE_PATTERN, _DATE_PATTERN):
            remaining = pattern.sub("", remaining)
        remaining = re.sub(r"\b(?:day after tomorrow|today|tomorrow)\b", "", remaining)
        if set(re.findall(r"\b\w+\b", remaining)) - {
            "on",
            "for",
            "from",
            "to",
            "through",
            "until",
            "till",
            "and",
            "please",
            "the",
        }:
            return {}
        dates, invalid = _parse_dates(message, services)
        if dates and not invalid and len(dates) <= 31:
            return {"dates": [day.isoformat() for day in dates]}
    return {}


def normalize_leave_type(value: str | None, services: RuntimeServices) -> str | None:
    if not value:
        return None
    text = " ".join(re.sub(r"[-_]", " ", value.casefold()).split())
    mapping = services.settings.zoho.get("leave_type_names", {})
    for category in services.leave_rules.leave_categories:
        label = mapping.get(category) if isinstance(mapping, dict) else None
        names = {category.replace("_", " ")}
        if isinstance(label, str):
            normalized = " ".join(label.casefold().split())
            names.update({normalized, normalized.removesuffix(" leave")})
        if text in names:
            return category
    return None


def looks_like_leave_follow_up(message: str, services: RuntimeServices) -> bool:
    """Detect date or leave-type replies that belong to a leave request draft."""
    if re.search(
        r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{4}|"
        r"today|tomorrow|morning|afternoon|first half|second half|"
        r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
        r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|"
        r"dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?|"
        r"\d{1,2}(?:st|nd|rd|th)?\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|"
        r"apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|"
        r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?))\b",
        message,
        re.IGNORECASE,
    ):
        return True
    mappings = services.settings.zoho.get("leave_type_names", {})
    terms = [category.replace("_", " ") for category in services.leave_rules.leave_categories]
    if isinstance(mappings, dict):
        terms.extend(str(value) for value in mappings.values() if isinstance(value, str))
    normalized = " ".join(
        "".join(
            character.casefold() if character.isalnum() else " " for character in message
        ).split()
    )
    has_type = any(
        term
        and " ".join(
            "".join(
                character.casefold() if character.isalnum() else " " for character in term
            ).split()
        )
        in normalized
        for term in terms
    )
    return has_type and len(message.split()) <= 5


def _parse_leave_type(message: str, services: RuntimeServices) -> str | None:
    mappings = services.settings.zoho.get("leave_type_names", {})
    options: list[tuple[int, str, str]] = []
    for category in services.leave_rules.leave_categories:
        names = [category.replace("_", " ")]
        if isinstance(mappings, dict) and isinstance(mappings.get(category), str):
            names.append(mappings[category])
        for name in names:
            normalized = " ".join(name.casefold().split())
            if normalized and re.search(rf"\b{re.escape(normalized)}\b", message.casefold()):
                options.append((len(normalized), category, normalized))
    return max(options)[1] if options else None


def _leave_type_options(services: RuntimeServices) -> str:
    mappings = services.settings.zoho.get("leave_type_names", {})
    names = [
        mappings.get(category, category.replace("_", " ")).title()
        if isinstance(mappings, dict)
        else category.replace("_", " ").title()
        for category in services.leave_rules.leave_categories
    ]
    return ", ".join(names)


def _parse_dates(message: str, services: RuntimeServices) -> tuple[list[date], bool]:
    today = _organization_today(services)
    month_range = _MONTH_RANGE_PATTERN.search(message)
    day_month_range = _DAY_MONTH_RANGE_PATTERN.search(message) if month_range is None else None
    if month_range or day_month_range:
        if month_range:
            month_name = month_range.group(1)
            start_day, end_day, year_value = (
                month_range.group(2),
                month_range.group(3),
                month_range.group(4),
            )
        else:
            assert day_month_range is not None
            start_day, end_day, month_name, year_value = day_month_range.groups()
        try:
            month = datetime.strptime(month_name, "%b").month
        except ValueError:
            month = datetime.strptime(month_name, "%B").month
        year = int(year_value or today.year)
        try:
            start = date(year, month, int(start_day))
            end = date(year, month, int(end_day))
        except ValueError:
            return [], True
        if end < start:
            return [], True
        return [
            date.fromordinal(day) for day in range(start.toordinal(), end.toordinal() + 1)
        ], False
    matches = list(_DATE_PATTERN.finditer(message))
    if not matches:
        lowered = message.casefold()
        if re.search(r"\bday after tomorrow\b", lowered):
            return [today + timedelta(days=2)], False
        if re.search(r"\btomorrow\b", lowered):
            return [today + timedelta(days=1)], False
        if re.search(r"\btoday\b", lowered):
            return [today], False
    values: list[date] = []
    for match in matches:
        text = match.group().strip()
        parsed = _parse_one_date(text, today.year)
        if parsed is None:
            return [], True
        values.append(parsed)
    if len(values) == 2:
        between = message[matches[0].end() : matches[1].start()].casefold()
        if re.search(r"\b(to|through|until|till)\b|â€“|â€”", between) or between.strip() in {
            "-",
            "to",
        }:
            step = 1 if values[1] >= values[0] else -1
            return [
                date.fromordinal(day)
                for day in range(
                    values[0].toordinal(),
                    values[1].toordinal() + step,
                    step,
                )
            ], False
    return sorted(set(values)), False


def parse_leave_date_mentions(message: str, services: RuntimeServices) -> tuple[list[date], bool]:
    """Parse explicit date mentions for selecting an existing leave request."""
    return _parse_dates(message, services)


def _organization_today(services: RuntimeServices) -> date:
    attendance = services.settings.zoho.get("attendance", {})
    timezone = attendance.get("timezone", "Asia/Kolkata") if isinstance(attendance, dict) else None
    return datetime.now(ZoneInfo(timezone)).date() if isinstance(timezone, str) else date.today()


def _parse_one_date(value: str, default_year: int) -> date | None:
    ordinal = re.search(r"\b(\d{1,2})(st|nd|rd|th)\b", value, re.IGNORECASE)
    if ordinal:
        day = int(ordinal.group(1))
        suffix = ordinal.group(2).casefold()
        expected_suffix = (
            "th" if day % 100 in {11, 12, 13} else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
        )
        if suffix != expected_suffix:
            return None
        value = f"{value[: ordinal.start()]}{day}{value[ordinal.end() :]}"

    formats = (
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%b %d, %Y",
        "%B %d, %Y",
        "%b %d %Y",
        "%B %d %Y",
        "%d %b %Y",
        "%d %B %Y",
    )
    for format_string in formats:
        try:
            return datetime.strptime(value, format_string).date()
        except ValueError:
            continue
    for format_string in ("%b %d", "%B %d", "%d %b", "%d %B"):
        try:
            parsed = datetime.strptime(value, format_string)
            return date(default_year, parsed.month, parsed.day)
        except ValueError:
            continue
    return None


class OptionalHolidayDateError(ValueError):
    """The selected dates do not match the employee's optional holiday calendar."""


def _validate_optional_holiday_dates(
    services: RuntimeServices, employee_id: str, dates: list[date]
) -> None:
    years = sorted({day.year for day in dates})
    holidays: set[Holiday] = set()
    for year in years:
        start, end = date(year, 1, 1), date(year, 12, 31)
        holidays.update(
            holiday
            for holiday in services.leave_repo.list_holidays(employee_id, start, end)
            if holiday.optional and start <= holiday.day <= end
        )

    unavailable = sorted(set(dates) - {holiday.day for holiday in holidays})
    if not unavailable:
        return
    selected = ", ".join(day.isoformat() for day in unavailable)
    heading = f"These dates are outside your optional holiday calendar: {selected}."
    if not holidays:
        period = ", ".join(str(year) for year in years)
        raise OptionalHolidayDateError(
            f"{heading} Zoho People lists no optional holidays for you in {period}."
        )
    options = "\n".join(
        f"- {holiday.day.isoformat()} · {holiday.name}"
        for holiday in sorted(holidays, key=lambda item: (item.day, item.name))
    )
    raise OptionalHolidayDateError(f"{heading}\n\nChoose a date from this list:\n\n{options}")


def prepare_leave_request(
    services: RuntimeServices,
    employee_id: str,
    leave_type: str,
    selected_days: list[LeaveDay],
    reason: str | None = None,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> tuple[LeaveRequest, LeaveBalance]:
    """Prepare the selected dates and show the current balance before confirmation."""
    normalized_type = leave_type.strip()
    if not normalized_type:
        raise ValueError("Choose a leave type.")
    if not selected_days:
        raise ValueError("Choose at least one leave date.")
    dates = [day.leave_date for day in selected_days]
    if len(set(dates)) != len(dates):
        raise ValueError("A leave date cannot be selected more than once.")
    request_start = start_date or min(dates)
    request_end = end_date or max(dates)
    if request_start > request_end or any(
        day.leave_date < request_start or day.leave_date > request_end for day in selected_days
    ):
        raise ValueError("Every selected leave date must be within the requested date range.")

    if normalized_type not in services.leave_rules.leave_categories:
        raise ValueError(f"Leave type {normalized_type!r} is not configured.")
    if normalized_type == "optional_holiday":
        _validate_optional_holiday_dates(services, employee_id, dates)
    requested_days = float(leave_day_count(selected_days))
    balance = services.leave_repo.get_balance(employee_id, normalized_type)
    if requested_days > balance.available_days:
        raise ValueError(
            f"You don't have sufficient leave balance for this request. "
            f"You requested {requested_days:g} day(s) and have "
            f"{balance.available_days:g} day(s) available."
        )
    prepared = LeaveRequest(
        employee_id=employee_id,
        leave_type=normalized_type,
        start_date=request_start,
        end_date=request_end,
        requested_days=requested_days,
        reason=reason.strip() if reason and reason.strip() else None,
        days=selected_days,
    )
    return prepared, balance


def submit_leave_request(services: RuntimeServices, prepared: LeaveRequest) -> LeaveRequest:
    """Submit an already-previewed leave request and audit the confirmed write."""
    try:
        submitted = services.leave_repo.create_request(prepared)
    except (ValidationError, ConflictError) as exc:
        raise type(exc)(_explain_zoho_rejection(services, str(exc))) from exc
    except IntegrationError as exc:
        if not isinstance(exc, RequestRejectedError) and exc.status_code not in {
            400,
            401,
            403,
            409,
            422,
            429,
        }:
            raise
        code = exc.provider_code or (f"HTTP {exc.status_code}" if exc.status_code else "")
        facts = (
            f"Zoho rejected the request with code {code}."
            if code
            else "Zoho rejected the request without providing a reason."
        )
        raise ValidationError(_explain_zoho_rejection(services, facts)) from exc
    services.auditor.record(
        AuditEvent(
            employee_id=prepared.employee_id,
            action="leave_request_submitted",
            details={
                "leave_type": submitted.leave_type,
                "start_date": submitted.start_date.isoformat(),
                "end_date": submitted.end_date.isoformat(),
                "requested_days": submitted.requested_days,
            },
        )
    )
    return submitted


def _explain_zoho_rejection(services: RuntimeServices, facts: str) -> str:
    """Explain a confirmed provider rejection without sending employee data to the model."""
    try:
        answer = services.llm.generate(
            "answer",
            "Explain the following Zoho People leave rejection in one or two plain sentences. "
            "Use only the supplied facts or the literal meaning of the error code. "
            "If the exact rule is unknown, say so. Never invent a policy, claim leave was "
            "submitted, or suggest bypassing a rule. Keep any error code unchanged.\n"
            f"Zoho rejection facts: {facts}",
        ).strip()
    except (IntegrationError, RuntimeError, ValueError):
        answer = ""
    if not answer or len(answer) > 500 or answer.startswith("Welcome."):
        answer = facts
    return f"{answer} Check the request details in Zoho People before trying again."
