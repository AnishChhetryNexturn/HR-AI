from typing import Any

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    """Chat message or interrupt-resume payload."""

    thread_id: str = Field(min_length=1)
    message: str | None = None
    resume_payload: Any | None = None


class ChatResponse(BaseModel):
    """Graph response, including an optional human confirmation interrupt."""

    thread_id: str
    intent: str | None = None
    response: str | None = None
    citations: list[str] = Field(default_factory=list)
    interrupts: list[Any] = Field(default_factory=list)


class HealthResponse(BaseModel):
    """Service liveness response."""

    status: str


class AuthStatusResponse(BaseModel):
    """Whether external sign-in is required and whether this request is signed in."""

    login_required: bool
    authenticated: bool
    payroll_enabled: bool = True
