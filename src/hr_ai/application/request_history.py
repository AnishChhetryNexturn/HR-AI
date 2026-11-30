import re

_STATUS_ALIASES = {
    "approved": {"approved"},
    "rejected": {"rejected", "denied", "declined"},
    "pending": {"pending", "waiting for approval", "awaiting approval", "pending approval"},
    "cancelled": {"cancelled", "canceled", "withdrawn"},
}
_STATUS_PATTERN = re.compile(
    r"\b(?:waiting for approval|awaiting approval|pending approval|approved|rejected|denied|"
    r"declined|pending|cancelled|canceled|withdrawn)\b",
    re.IGNORECASE,
)
_FOLLOW_UP_WORDS = set(
    [
        "and",
        "or",
        "show",
        "list",
        "see",
        "view",
        "check",
        "get",
        "tell",
        "give",
        "me",
        "my",
        "only",
        "just",
        "the",
        "requests",
        "request",
        "ones",
        "them",
        "those",
        "which",
        "are",
        "were",
        "is",
        "about",
        "how",
        "what",
        "please",
        "can",
        "you",
        "could",
        "would",
        "filter",
        "to",
        "now",
    ]
)


def requested_statuses(message: str) -> set[str]:
    values = {match.group().lower() for match in _STATUS_PATTERN.finditer(message)}
    return {status for status, aliases in _STATUS_ALIASES.items() if values & aliases}


def matches_status(status: str | None, filters: set[str]) -> bool:
    normalized = re.sub(r"[_-]+", " ", (status or "").lower())
    normalized = " ".join(normalized.split())
    return not filters or any(normalized in _STATUS_ALIASES[key] for key in filters)


def is_status_follow_up(message: str) -> bool:
    if not requested_statuses(message):
        return False
    remaining = _STATUS_PATTERN.sub("", message)
    return set(re.findall(r"\b\w+\b", remaining.lower())) <= _FOLLOW_UP_WORDS


def status_label(filters: set[str]) -> str:
    return " or ".join(sorted(filters))


def bare_request_id(message: str) -> str | None:
    match = re.fullmatch(r"\s*#?((?:[A-Za-z]+-)?\d[\w-]{0,63})[.?!]?\s*", message)
    return match.group(1) if match else None
