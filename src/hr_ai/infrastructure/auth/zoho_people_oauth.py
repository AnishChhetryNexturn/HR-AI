"""Zoho Accounts OAuth login and per-employee token management."""

import json
import time
from dataclasses import dataclass
from secrets import token_urlsafe
from urllib.parse import urlencode

import httpx


@dataclass
class _EmployeeTokens:
    employee_id: str
    email: str
    record_id: str
    access_token: str
    refresh_token: str
    expires_at: float


class ZohoPeopleOAuthAuthenticator:
    """Resolve the current employee through their Zoho Accounts authorization."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        accounts_url: str,
        people_url: str,
        redirect_uri: str,
        scopes: str,
        oauth_state_ttl_seconds: int,
        session_ttl_seconds: int,
        client: httpx.Client | None = None,
    ) -> None:
        if not client_id or not client_secret:
            raise ValueError("Zoho OAuth client ID and secret must be configured")
        if not redirect_uri or not scopes:
            raise ValueError("Zoho OAuth redirect URI and scopes must be configured")
        if oauth_state_ttl_seconds <= 0 or session_ttl_seconds <= 0:
            raise ValueError("Zoho OAuth state and session lifetimes must be positive")
        self._client_id = client_id
        self._client_secret = client_secret
        self._accounts_url = accounts_url.rstrip("/")
        self._people_url = people_url.rstrip("/")
        self._redirect_uri = redirect_uri
        self._scopes = scopes
        self._oauth_state_ttl_seconds = oauth_state_ttl_seconds
        self._session_ttl_seconds = session_ttl_seconds
        self._client = client or httpx.Client(timeout=20.0)
        self._states: dict[str, float] = {}
        self._sessions: dict[str, tuple[str, float]] = {}
        self._employees: dict[str, _EmployeeTokens] = {}

    def begin_login(self) -> tuple[str, str]:
        """Create a short-lived OAuth state and return the Zoho authorization URL."""
        now = time.monotonic()
        self._states = {
            key: expires_at for key, expires_at in self._states.items() if expires_at > now
        }
        state = token_urlsafe(32)
        self._states[state] = now + self._oauth_state_ttl_seconds
        query = urlencode(
            {
                "client_id": self._client_id,
                "response_type": "code",
                "redirect_uri": self._redirect_uri,
                "scope": self._scopes,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
            }
        )
        return f"{self._accounts_url}/oauth/v2/auth?{query}", state

    def complete_login(self, code: str, state: str) -> str:
        """Exchange a Zoho authorization code and create an opaque app session."""
        expires_at = self._states.pop(state, None)
        if expires_at is None or expires_at < time.monotonic():
            raise PermissionError("Zoho login state is invalid or expired")
        if not code:
            raise PermissionError("Zoho authorization code is required")

        token_data = self._post_form(
            f"{self._accounts_url}/oauth/v2/token",
            {
                "grant_type": "authorization_code",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "redirect_uri": self._redirect_uri,
                "code": code,
            },
        )
        access_token = token_data.get("access_token")
        refresh_token = token_data.get("refresh_token")
        expires_in = token_data.get("expires_in")
        if not isinstance(access_token, str) or not isinstance(refresh_token, str):
            raise RuntimeError("Zoho OAuth response did not contain required tokens")
        try:
            lifetime = int(str(expires_in))
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Zoho OAuth response contained an invalid token lifetime") from exc
        if lifetime <= 0:
            raise RuntimeError("Zoho OAuth response contained an invalid token lifetime")

        profile = self._get_json(
            f"{self._accounts_url}/oauth/user/info",
            access_token=access_token,
        )
        email = profile.get("Email") or profile.get("email")
        if not isinstance(email, str) or not email.strip():
            raise PermissionError("Zoho Accounts did not provide an email address")

        record_id, employee_id = self._find_employee(email.strip(), access_token)
        session_id = token_urlsafe(32)
        self._employees[employee_id] = _EmployeeTokens(
            employee_id=employee_id,
            email=email.strip(),
            record_id=record_id,
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=time.monotonic() + lifetime,
        )
        self._sessions[session_id] = (
            employee_id,
            time.monotonic() + self._session_ttl_seconds,
        )
        return session_id

    def authenticate(self, credential: str | None) -> str:
        """Resolve an opaque app session to its verified Zoho employee ID."""
        if not credential:
            raise PermissionError("Zoho sign-in is required")
        session = self._sessions.get(credential)
        if session is None:
            raise PermissionError("Zoho session is invalid or expired")
        employee_id, expires_at = session
        if expires_at <= time.monotonic():
            self.logout(credential)
            raise PermissionError("Zoho session is invalid or expired")
        self.get_access_token(employee_id)
        return employee_id

    def logout(self, session_id: str) -> None:
        """Invalidate an app session and discard its in-memory Zoho tokens if unused."""
        session = self._sessions.pop(session_id, None)
        employee_id = session[0] if session else None
        if employee_id is not None and all(
            active_employee != employee_id
            for active_employee, _expires_at in self._sessions.values()
        ):
            self._employees.pop(employee_id, None)

    def get_access_token(self, employee_id: str) -> str:
        """Return a live Zoho access token, refreshing it when close to expiry."""
        try:
            employee = self._employees[employee_id]
        except KeyError as exc:
            raise PermissionError("Zoho employee session is unavailable") from exc
        if employee.expires_at > time.monotonic() + 60:
            return employee.access_token
        token_data = self._post_form(
            f"{self._accounts_url}/oauth/v2/token",
            {
                "grant_type": "refresh_token",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "refresh_token": employee.refresh_token,
            },
        )
        access_token = token_data.get("access_token")
        expires_in = token_data.get("expires_in")
        if not isinstance(access_token, str):
            raise RuntimeError("Zoho refresh response did not contain an access token")
        try:
            lifetime = int(str(expires_in))
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Zoho refresh response contained an invalid token lifetime") from exc
        if lifetime <= 0:
            raise RuntimeError("Zoho refresh response contained an invalid token lifetime")
        employee.access_token = access_token
        employee.expires_at = time.monotonic() + lifetime
        return access_token

    def get_employee_email(self, employee_id: str) -> str:
        """Return the email verified during this employee's Zoho sign-in."""
        try:
            return self._employees[employee_id].email
        except KeyError as exc:
            raise PermissionError("Zoho employee session is unavailable") from exc

    def get_employee_record_id(self, employee_id: str) -> str:
        """Return the Zoho People record ID verified during sign-in."""
        try:
            return self._employees[employee_id].record_id
        except KeyError as exc:
            raise PermissionError("Zoho employee session is unavailable") from exc

    def _find_employee(self, email: str, access_token: str) -> tuple[str, str]:
        result = self._get_json(
            f"{self._people_url}/api/forms/employee/getRecords",
            access_token=access_token,
            params={
                "searchParams": json.dumps(
                    {
                        "searchField": "EmailID",
                        "searchOperator": "Is",
                        "searchText": email,
                    }
                )
            },
        )
        response = result.get("response")
        records = response.get("result") if isinstance(response, dict) else None
        if not isinstance(records, list):
            raise RuntimeError("Zoho People employee lookup returned an invalid response")
        for item in records:
            if not isinstance(item, dict):
                continue
            for record_id, values in item.items():
                candidates = values if isinstance(values, list) else [values]
                for record in candidates:
                    if not isinstance(record, dict):
                        continue
                    record_email = record.get("EmailID")
                    employee_id = record.get("EmployeeID")
                    if (
                        isinstance(record_email, str)
                        and record_email.casefold() == email.casefold()
                        and isinstance(employee_id, str)
                        and employee_id
                    ):
                        return str(record.get("Zoho_ID", record_id)), employee_id
        raise PermissionError("This Zoho account is not mapped to an active People employee")

    def _post_form(self, url: str, data: dict[str, str]) -> dict[str, object]:
        try:
            response = self._client.post(url, data=data)
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError as exc:
            raise RuntimeError("Zoho OAuth request failed") from exc
        except ValueError as exc:
            raise RuntimeError("Zoho OAuth returned an invalid JSON response") from exc
        if not isinstance(payload, dict) or payload.get("error"):
            raise PermissionError("Zoho OAuth rejected the authorization")
        return payload

    def _get_json(
        self,
        url: str,
        access_token: str,
        params: dict[str, str] | None = None,
    ) -> dict[str, object]:
        try:
            response = self._client.get(
                url,
                params=params,
                headers={"Authorization": f"Zoho-oauthtoken {access_token}"},
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError as exc:
            raise RuntimeError("Zoho API request failed") from exc
        except ValueError as exc:
            raise RuntimeError("Zoho API returned an invalid JSON response") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("Zoho API returned an invalid response")
        return payload
