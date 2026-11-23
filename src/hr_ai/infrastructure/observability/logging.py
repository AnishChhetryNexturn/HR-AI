import logging
import re


class PiiMaskingFilter(logging.Filter):
    """Mask common email and phone values from log messages."""

    def __init__(self, patterns: list[str]) -> None:
        super().__init__()
        self._patterns = [re.compile(pattern, re.IGNORECASE) for pattern in patterns]

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str) and record.args:
            record.msg = record.getMessage()
            record.args = ()
        if isinstance(record.msg, str):
            for pattern in self._patterns:
                record.msg = pattern.sub("[REDACTED]", record.msg)
        return True


def configure_logging(
    level: str = "INFO", mask_pii: bool = True, patterns: list[str] | None = None
) -> None:
    """Configure standard structured-friendly application logging."""
    level_value = logging.getLevelNamesMapping().get(level.upper())
    if not isinstance(level_value, int):
        raise ValueError(f"Unknown logging level {level!r}")
    logging.basicConfig(
        level=level_value,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    if mask_pii:
        if not patterns:
            raise ValueError("PII masking is enabled but no masking patterns are configured")
        logging.getLogger().addFilter(PiiMaskingFilter(patterns))
