"""Opt-in, request-scoped latency logs without request or provider payloads."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter
from uuid import uuid4

logger = logging.getLogger(__name__)
_request_id: ContextVar[str | None] = ContextVar("latency_request_id", default=None)


@contextmanager
def latency_scope(enabled: bool) -> Iterator[None]:
    if not enabled:
        yield
        return
    context = _request_id.set(uuid4().hex)
    try:
        with timed_stage("chat.total"):
            yield
    finally:
        _request_id.reset(context)


@contextmanager
def timed_stage(stage: str) -> Iterator[None]:
    request_id = _request_id.get()
    if request_id is None or not logger.isEnabledFor(logging.INFO):
        yield
        return
    started = perf_counter()
    outcome = "error"
    try:
        yield
        outcome = "ok"
    finally:
        logger.info(
            "Latency request_id=%s stage=%s duration_ms=%.1f outcome=%s",
            request_id,
            stage,
            (perf_counter() - started) * 1000,
            outcome,
        )
