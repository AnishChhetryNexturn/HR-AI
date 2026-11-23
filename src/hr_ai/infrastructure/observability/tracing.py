import logging
from collections.abc import Iterator
from contextlib import contextmanager

logger = logging.getLogger(__name__)


@contextmanager
def trace_operation(name: str) -> Iterator[None]:
    """Minimal tracing hook that can later be replaced by an external tracer."""
    logger.debug("operation_started name=%s", name)
    try:
        yield
    finally:
        logger.debug("operation_finished name=%s", name)
