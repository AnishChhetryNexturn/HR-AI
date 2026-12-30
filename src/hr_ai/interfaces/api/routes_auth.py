import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from hr_ai.domain.ports.oauth_login import OAuthLogin
from hr_ai.interfaces.api.deps import authenticate_employee, get_container
from hr_ai.interfaces.api.routes_salesforce_chat import salesforce_zoho_callback
from hr_ai.interfaces.api.schemas import AuthStatusResponse

router = APIRouter(tags=["Authentication"])
bearer = HTTPBearer(auto_error=False)


def _oauth_login(request: Request) -> OAuthLogin:
    oauth = get_container(request).oauth_login
    if oauth is None:
        raise HTTPException(status_code=404, detail="Zoho sign-in is not enabled")
    return oauth


def _secure_cookie(request: Request) -> bool:
    return get_container(request).settings.environment != "local"


def _cookie_ttl(request: Request, key: str) -> int:
    value = get_container(request).settings.zoho.get(key)
    if not isinstance(value, int) or value <= 0:
        raise HTTPException(status_code=500, detail=f"Invalid Zoho {key} configuration")
    return value


@router.get("/auth/status", response_model=AuthStatusResponse)
def auth_status(request: Request) -> AuthStatusResponse:
    """Report whether Zoho sign-in is configured and whether this request is signed in."""
    container = get_container(request)
    try:
        employee_id = authenticate_employee(
            container,
            None,
            request,
        )
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        return AuthStatusResponse(
            login_required=container.oauth_login is not None,
            authenticated=False,
        )
    return AuthStatusResponse(
        login_required=container.oauth_login is not None,
        authenticated=bool(employee_id),
        employee_id=employee_id,
    )


@router.get("/auth/login")
def login(request: Request) -> RedirectResponse:
    """Start the Zoho Accounts OAuth authorization-code flow."""
    oauth = _oauth_login(request)
    url, state = oauth.begin_login()
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(
        "hr_ai_oauth_state",
        state,
        httponly=True,
        secure=_secure_cookie(request),
        samesite="lax",
        max_age=_cookie_ttl(request, "oauth_state_ttl_seconds"),
        path="/auth",
    )
    return response


@router.get("/auth/zoho/callback")
@router.get("/auth/callback", include_in_schema=False)
def callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    start: str | None = None,
) -> Response:
    """Validate OAuth state, complete Zoho login, and set an HttpOnly app cookie."""
    if error:
        raise HTTPException(status_code=401, detail="Zoho authorization was not completed")
    salesforce_state = request.cookies.get("hr_ai_salesforce_state", "")
    if start is not None or (
        state
        and salesforce_state
        and secrets.compare_digest(state.encode(), salesforce_state.encode())
    ):
        return salesforce_zoho_callback(request, start=start, state=state, code=code)
    expected_state = request.cookies.get("hr_ai_oauth_state")
    if (
        not code
        or not state
        or not expected_state
        or not secrets.compare_digest(state, expected_state)
    ):
        raise HTTPException(status_code=400, detail="Zoho OAuth state validation failed")
    try:
        session_id = _oauth_login(request).complete_login(code, state)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    home_url = str(get_container(request).settings.zoho.get("home_url", "/"))
    response = RedirectResponse(home_url, status_code=303)
    response.set_cookie(
        "hr_ai_session",
        session_id,
        httponly=True,
        secure=_secure_cookie(request),
        samesite="lax",
        max_age=_cookie_ttl(request, "session_ttl_seconds"),
        path="/",
    )
    response.delete_cookie("hr_ai_oauth_state", path="/auth")
    return response


@router.post("/auth/logout", status_code=204)
def logout(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)] = None,
) -> Response:
    """Invalidate the current Zoho session and clear its browser cookie."""
    session_id = credentials.credentials if credentials else request.cookies.get("hr_ai_session")
    if session_id:
        oauth = get_container(request).oauth_login
        if oauth is not None:
            oauth.logout(session_id)
    return _clear_session_cookie(request)


@router.post("/auth/logout-everywhere", status_code=204)
def logout_everywhere(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)] = None,
) -> Response:
    """Revoke all NexHR sessions belonging to the current OAuth session's employee."""
    session_id = credentials.credentials if credentials else request.cookies.get("hr_ai_session")
    if not session_id:
        raise HTTPException(status_code=401, detail="Zoho sign-in is required")
    try:
        _oauth_login(request).logout_everywhere(session_id)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    return _clear_session_cookie(request)


def _clear_session_cookie(request: Request) -> Response:
    response = Response(status_code=204)
    response.delete_cookie(
        "hr_ai_session",
        secure=_secure_cookie(request),
        samesite="lax",
        path="/",
    )
    return response
