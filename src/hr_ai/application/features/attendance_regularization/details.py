import re
from datetime import date, time, timedelta

_DATE = r"\b(?:today|yesterday|\d{4}-\d{2}-\d{2})\b"
_TIME = r"\b(\d{1,2})(?::([0-5]\d))\s*(am|pm)?\b|\b(\d{1,2})\s*(am|pm)\b"
_REASON = r"\b(?:check|clock)(?:\s+me)?[ -]+(in|out)\b"
_LABELLED_TIME = re.compile(rf"{_REASON}\s*(?:(?:was|at)\s+|:\s*)?(?P<punch_time>{_TIME})")


def _normalize_time_words(message: str) -> str:
    return re.sub(
        r"(?<=\d)\s+in (?:the )?(morni?n?g|afternoon|evening)\b",
        lambda match: " am" if match.group(1).startswith("morn") else " pm",
        message,
    )


def confirms_both_missing(message: str) -> bool:
    return message.casefold().strip().rstrip(".!?") in {
        "both",
        "both punches",
        "both are missing",
        "both punches are missing",
    }


def is_follow_up(message: str) -> bool:
    text = _normalize_time_words(message.casefold().strip().rstrip(".!?"))
    return bool(
        re.fullmatch(rf"(?:on )?{_DATE}", text)
        or re.fullmatch(rf"(?:at )?(?:{_TIME})", text)
        or re.fullmatch(rf"(?:forgot to |missed (?:my )?)?{_REASON}", text)
        or confirms_both_missing(text)
        or text in {"am", "pm", "cancel", "never mind"}
    )


def matches_expected_reply(message: str, awaiting: str) -> bool:
    text = _normalize_time_words(message.casefold().strip().rstrip(".!?"))
    if awaiting == "punch_date":
        return bool(re.fullmatch(rf"(?:on )?{_DATE}", text))
    if awaiting == "punch_reason":
        return confirms_both_missing(text) or bool(
            re.fullmatch(rf"(?:forgot to |missed (?:my )?)?{_REASON}", text)
        )
    if awaiting in {"punch_time", "checkout_time"}:
        return bool(re.fullmatch(rf"(?:at )?(?:{_TIME})", text))
    return awaiting in {"punch_meridiem", "checkout_meridiem"} and text in {"am", "pm"}


def collect_details(message: str, pending: dict[str, str], today: date) -> dict[str, str]:
    details = pending.copy()
    text = _normalize_time_words(message.casefold().strip().rstrip(".!?"))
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


def collect_single_day_punches(
    message: str, pending: dict[str, str], today: date
) -> dict[str, str] | None:
    text = _normalize_time_words(message.casefold())
    if len(re.findall(_DATE, text)) > 1 or re.search(r"\b(?:week|month|custom)\b", text):
        return None
    both = bool(re.search(r"\b(?:missed|forgot)\b.*\bboth(?: punches)?\b", text))
    if both:
        text = re.sub(
            rf"\bfrom\s+(?P<start>{_TIME})\s+(?:to|until)\s+(?P<end>{_TIME})",
            r"check in at \g<start> and check out at \g<end>",
            text,
        )
    labelled = list(_LABELLED_TIME.finditer(text))
    directions = {match[1] for match in labelled}
    if not both and directions != {"in", "out"}:
        return None
    if len(labelled) != len(directions):
        return None
    details = collect_details(_LABELLED_TIME.sub("", text), pending, today)
    details.update(reason="Forgot to check-in", both_missing="yes")
    for match in labelled:
        punch = collect_details(match["punch_time"], {}, today)
        if match[1] == "in":
            details.pop("ambiguous_time", None)
            details.update(punch)
        elif "time" in punch:
            details.pop("checkout_ambiguous_time", None)
            details["check_out_time"] = punch["time"]
        elif "ambiguous_time" in punch:
            details["checkout_ambiguous_time"] = punch["ambiguous_time"]
    return details
