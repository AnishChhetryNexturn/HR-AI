from typing import cast

from fastapi import HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials

from hr_ai.application.runtime import RuntimeServices
from hr_ai.container import RuntimeContainer


def get_container(request: Request) -> RuntimeContainer:
    """Resolve the app-scoped container."""
    return cast("RuntimeContainer", request.app.state.container)


def authenticate_employee(
    container: RuntimeServices, credentials: HTTPAuthorizationCredentials | None
) -> str:
    """Resolve employee identity only through the configured authenticator."""
    try:
        return container.auth.authenticate(credentials.credentials if credentials else None)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
