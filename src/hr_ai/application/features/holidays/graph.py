import re
from calendar import month_name, monthrange
from datetime import date, timedelta
from typing import Any

from hr_ai.application.attendance import current_attendance_time
from hr_ai.application.features.leave_request.tools import parse_leave_date_mentions
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.errors import IntegrationError, NotFoundError


class InvalidHolidayYear(ValueError):
    pass


def _calendar_year(value: str) -> int:
    if len(value) != 4 or not 1 <= int(value) <= 9999:
        raise InvalidHolidayYear
    return int(value)


def _period(state: GraphState, services: RuntimeServices, today: date) -> tuple[date, date]:
    message = state["message"].casefold()
    dates, invalid = parse_leave_date_mentions(message, services)
    if invalid or len(dates) > 2:
        raise ValueError("Give me one holiday date or a start and end date.")
    if dates:
        return dates[0], dates[-1]
    relative = re.search(r"\b(last|this|next) (week|month|year)\b", message)
    if relative:
        offset = {"last": -1, "this": 0, "next": 1}[relative[1]]
        if relative[2] == "week":
            start = today + timedelta(days=offset * 7 - today.weekday())
            return start, start + timedelta(days=6)
        if relative[2] == "year":
            year = today.year + offset
            return date(year, 1, 1), date(year, 12, 31)
        year, month = divmod(today.year * 12 + today.month - 1 + offset, 12)
        return date(year, month + 1, 1), date(year, month + 1, monthrange(year, month + 1)[1])
    month_lookup = {name.casefold(): index for index, name in enumerate(month_name) if name}
    named = re.search(r"\b(" + "|".join(month_lookup) + r")(?:\s+([0-9]{3,}))?\b", message)
    if named:
        year = _calendar_year(named[2]) if named[2] else today.year
        month = month_lookup[named[1]]
        return date(year, month, 1), date(year, month, monthrange(year, month)[1])
    year_match = re.search(
        r"\b(?:year\s+|(?:in|for|during|of)\s+(?:the\s+)?|holidays?\s+)([0-9]{3,})\b",
        message,
    )
    if year_match:
        year = _calendar_year(year_match[1])
        return date(year, 1, 1), date(year, 12, 31)
    if re.search(r"\btoday\b", message):
        return today, today
    if re.search(r"\btomorrow\b", message):
        tomorrow = today + timedelta(days=1)
        return tomorrow, tomorrow
    return today, today + timedelta(days=89)


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        employee_id = state["employee_id"]
        message = state["message"].casefold()
        optional = bool(re.search(r"\b(?:optional|restricted|floating) holidays?\b", message))
        public = bool(re.search(r"\b(?:public|regular|company|official) holidays?\b", message))
        if (
            optional
            and not public
            and re.search(
                r"\bbalance\b|\b(?:i|we) (?:have|can take)\b"
                r"|\bcan (?:i|we) take\b|\b(?:left|remaining)\b",
                message,
            )
        ):
            try:
                balance = services.leave_repo.get_balance(employee_id, "optional_holiday")
            except (IntegrationError, NotFoundError, RuntimeError):
                return {"response": "I couldn't load your optional holiday balance."}
            return {
                "response": (
                    f"You have **{balance.available_days:g} days** of optional holiday balance."
                )
            }
        try:
            start, end = _period(state, services, current_attendance_time(services).date())
            if end < start or (end - start).days > 365:
                return {"response": "Choose an ordered date range of up to 366 days."}
        except InvalidHolidayYear:
            return {"response": "Which year should I check? Enter a four-digit year, such as 2026."}
        except ValueError:
            return {"response": "Give me one valid holiday date or a start and end date."}
        try:
            holidays = services.leave_repo.list_holidays(employee_id, start, end)
        except (IntegrationError, NotFoundError, RuntimeError):
            return {"response": "I couldn't load your holiday calendar from Zoho People."}
        if optional != public:
            holidays = [holiday for holiday in holidays if holiday.optional == optional]
        named = re.search(r"\bis (.+?) (?:a|an) (?:public |optional )?holiday\b", message)
        if named and named[1] not in {"today", "tomorrow"}:
            name = named[1]
            holidays = [holiday for holiday in holidays if name in holiday.name.casefold()]
            if not holidays:
                return {
                    "response": f"I didn't find **{name}** in your holiday calendar for "
                    f"**{start} through {end}**."
                }
        if holidays and re.search(r"\bnext (?:public |optional )?holiday\b", message):
            next_day = min(holiday.day for holiday in holidays)
            holidays = [holiday for holiday in holidays if holiday.day == next_day]
        label = (
            "optional holidays"
            if optional and not public
            else ("public holidays" if public and not optional else "holidays")
        )
        period = str(start) if start == end else f"{start} through {end}"
        if not holidays:
            return {"response": f"Your holiday calendar lists no {label} for **{period}**."}
        rows = [
            f"- **{holiday.day}** · {holiday.name} "
            f"({'Optional' if holiday.optional else 'Public'}"
            f"{', half day' if holiday.half_day else ''})"
            for holiday in holidays
        ]
        count = len({holiday.day for holiday in holidays})
        return {
            "response": f"**{count} holiday {'date' if count == 1 else 'dates'}** · {period}\n\n"
            + "\n".join(rows)
        }

    return build_feature_subgraph(execute)
