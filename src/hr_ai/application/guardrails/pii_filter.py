import re


def mask_pii(value: str, patterns: list[str]) -> str:
    """Mask configured PII patterns in a string."""
    for pattern in patterns:
        value = re.sub(pattern, "[REDACTED]", value, flags=re.IGNORECASE)
    return value
