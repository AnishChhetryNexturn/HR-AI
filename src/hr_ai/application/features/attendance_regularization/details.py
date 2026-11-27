import re
from datetime import date, time, timedelta

_DATE = r"\b(?:today|yesterday|\d{4}-\d{2}-\d{2})\b"
_TIME = r"\b(\d{1,2})(?::([0-5]\d))\s*(am|pm)?\b|\b(\d{1,2})\s*(am|pm)\b"
_REASON = r"\b(?:check|clock)(?:\s+me)?[ -]+(in|out)\b"


def is_follow_up(message: str) -> bool:
    text = message.casefold().strip().rstrip(".!?")
    return bool(
        re.fullmatch(rf"(?:on )?{_DATE}", text)
        or re.fullmatch(rf"(?:at )?(?:{_TIME})", text)
        or re.fullmatch(rf"(?:forgot to |missed (?:my )?)?{_REASON}", text)
        or text in {"am", "pm", "both", "both punches", "cancel", "never mind"}
    )


def collect_details(message: str, pending: dict[str, str], today: date) -> dict[str, str]:
    details = pending.copy()
    text = message.casefold().strip()
    reasons = set(re.findall(_REASON, text))
    if len(reasons) == 1:
        details["reason"] = f"Forgot to check-{reasons.pop()}"
    dates = re.findall(_DATE, text)
    if len(dates) == 1:
        value = dates[0]
        details["worked_date"] = (
            (today - timedelta(days=int(value == "yesterday"))).isoformat()
            if value in {"today", "yesterday"}
            else value
        )
    times = list(re.finditer(_TIME, text))
    if len(times) == 1:
        hours, minutes, suffix, short_hours, short_suffix = times[0].groups()
        hour = int(hours or short_hours)
        minutes = minutes or "00"
        suffix = suffix or short_suffix
        details.pop("time", None)
        details.pop("ambiguous_time", None)
        if suffix and 1 <= hour <= 12:
            details["time"] = time(
                hour % 12 + (12 if suffix == "pm" else 0), int(minutes)
            ).isoformat()
        elif not suffix and hour < 24:
            if 1 <= hour <= 12 and len(hours) == 1:
                details["ambiguous_time"] = f"{hour}:{minutes}"
            else:
                details["time"] = time(hour, int(minutes)).isoformat()
    elif text in {"am", "pm"} and "ambiguous_time" in details:
        hours, minutes = details.pop("ambiguous_time").split(":")
        details["time"] = time(
            int(hours) % 12 + (12 if text == "pm" else 0), int(minutes)
        ).isoformat()
    return details


def has_multiple_dates_or_times(message: str) -> bool:
    return (
        len(re.findall(_DATE, message.casefold())) > 1
        or len(re.findall(_TIME, message.casefold())) > 1
        or bool(re.search(r"\b(?:week|month|custom|both)\b", message, re.IGNORECASE))
    )
