import logging
from collections.abc import Iterator
from contextlib import contextmanager
from time import perf_counter

logger = logging.getLogger(__name__)


@contextmanager
def timed(stage: str) -> Iterator[None]:
    start = perf_counter()
    try:
        yield
    finally:
        logger.info("Latency stage=%s duration_ms=%.1f", stage, (perf_counter() - start) * 1000)
