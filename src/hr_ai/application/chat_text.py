import re

_ACKNOWLEDGMENT = re.compile(
    r"^\s*(?:ok(?:ay)?|sure|alright|got it|thanks|thank you)[\s,.!:-]+"
    r"(?=(?:can|could|would)\s+you\b)",
    re.IGNORECASE,
)
_CAPABILITY_QUESTION = re.compile(r"^\s*(?:can|could|would)\s+you\b", re.IGNORECASE)


def without_acknowledgment(message: str) -> str:
    return _ACKNOWLEDGMENT.sub("", message, count=1)


def targets_another_employee(message: str) -> bool:
    text = message.casefold().replace("’", "'")
    records = (
        r"(?:profile|details|phone(?: number)?|email|salary|address|leave(?: balance| request)?"
        r"|attendance|regulari[sz]ation)"
    )
    return bool(
        re.search(r"\bon behalf of (?!me\b|myself\b)\w+", text)
        or re.search(r"\b(?:another|other) employee(?:'s)?\s+" + records + r"\b", text)
        or re.search(
            rf"\b{records}\s+(?:of|for)\s+"
            r"(?:another employee|other employees?|employee (?:id )?[\w-]*\d[\w-]*)\b",
            text,
        )
        or re.search(
            r"\b(?:profile|phone(?: number)?|email|salary|address|leave balance|attendance record)"
            r"\s+of\s+(?:[a-z][a-z'-]*\s+){1,3}[a-z][a-z'-]*[?.!]*\s*$",
            text,
        )
        or re.search(
            rf"\b(?!(?:today|yesterday|tomorrow|week|month|year|company|our|what|who|it)\b)"
            rf"[a-z][a-z-]*'s\s+{records}\b",
            text,
        )
    )


def is_capability_question(message: str) -> bool:
    return bool(_CAPABILITY_QUESTION.match(without_acknowledgment(message)))


def mentions_optional_holiday(message: str) -> bool:
    return bool(re.search(r"\boptional[\s_-]+holidays?\b", message, re.IGNORECASE))


def wants_fresh_chat(message: str) -> bool:
    text = " ".join(re.findall(r"[a-z]+", message.casefold()))
    return bool(
        re.fullmatch(
            r"(?:no )?(?:let s |lets |let me |let |please )?"
            r"(?:start (?:fresh|over|again)|restart(?: the)? chat|new chat)(?: please)?",
            text,
        )
    )


def starts_new_regularization(message: str) -> bool:
    text = without_acknowledgment(message).strip().casefold()
    return bool(
        re.match(
            r"^(?:(?:can|could|would) you |please |i want to )?"
            r"(?:a?pply|submit|create|start|request)\b.{0,35}\bregulari[sz]ation\b",
            text,
        )
    )


def requests_regularization_cancellation(message: str) -> bool:
    return bool(
        re.search(
            r"\b(?:cancel|cancle|cancell?ation|withdraw|revoke|delete)\b",
            message,
            re.IGNORECASE,
        )
        and re.search(r"\bregulari[sz]ation\b", message, re.IGNORECASE)
        and not re.search(r"\b(?:draft|cancelled|canceled|withdrawn)\b", message, re.IGNORECASE)
    )
