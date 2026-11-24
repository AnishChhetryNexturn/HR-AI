from typing import cast

from fastapi import HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials

from hr_ai.application.runtime import RuntimeServices
from hr_ai.container import RuntimeContainer


def get_container(request: Request) -> RuntimeContainer:
    """Resolve the app-scoped container."""
    return cast("RuntimeContainer", request.app.state.container)


def authenticate_employee(
    container: RuntimeServices,
    credentials: HTTPAuthorizationCredentials | None,
    request: Request | None = None,
) -> str:
    """Resolve employee identity only through the configured authenticator."""
    credential = (
        credentials.credentials
        if credentials
        else request.cookies.get("hr_ai_session")
        if request
        else None
    )
    try:
        return container.auth.authenticate(credential)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
