"""Zoho Accounts OAuth login and per-employee token management."""

import json
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from secrets import token_urlsafe
from time import time as epoch_time
from urllib.parse import urlencode

import httpx

from hr_ai.domain.ports.oauth_session_store import OAuthSessionStore, OAuthTokens
from hr_ai.infrastructure.observability.timing import timed_stage
from hr_ai.infrastructure.persistence.memory_oauth_sessions import MemoryOAuthSessionStore

logger = logging.getLogger(__name__)

_request_tokens: ContextVar[dict[tuple[object, str], OAuthTokens] | None] = ContextVar(
    "zoho_request_tokens", default=None
)


@contextmanager
def zoho_token_request_scope() -> Iterator[None]:
    scope = _request_tokens.set({})
    try:
        yield
    finally:
        _request_tokens.reset(scope)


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
        *,
        session_store: OAuthSessionStore | None = None,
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
        self._session_store = (
            session_store if session_store is not None else MemoryOAuthSessionStore()
        )

    def begin_login(self) -> tuple[str, str]:
        """Create a short-lived OAuth state and return the Zoho authorization URL."""
        now = time.monotonic()
        self._states = {
            key: expires_at for key, expires_at in self._states.items() if expires_at > now
        }
        state = token_urlsafe(32)
        self._states[state] = now + self._oauth_state_ttl_seconds
        return self.authorization_url(state, self._redirect_uri), state

    def authorization_url(self, state: str, redirect_uri: str) -> str:
        query = urlencode(
            {
                "client_id": self._client_id,
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "scope": self._scopes,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
            }
        )
        return f"{self._accounts_url}/oauth/v2/auth?{query}"

    def complete_login(self, code: str, state: str) -> str:
        """Exchange a Zoho authorization code and create an opaque app session."""
        expires_at = self._states.pop(state, None)
        if expires_at is None or expires_at < time.monotonic():
            raise PermissionError("Zoho login state is invalid or expired")
        return self.complete_verified_login(code, self._redirect_uri)

    def complete_verified_login(
        self, code: str, redirect_uri: str, *, expected_employee: str | None = None
    ) -> str:
        if not code:
            raise PermissionError("Zoho authorization code is required")

        token_data = self._post_form(
            f"{self._accounts_url}/oauth/v2/token",
            {
                "grant_type": "authorization_code",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "redirect_uri": redirect_uri,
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
        if expected_employee is not None and employee_id != expected_employee:
            self._revoke_refresh_token(
                OAuthTokens(email.strip(), record_id, access_token, refresh_token, 0)
            )
            raise PermissionError("Sign in with the Zoho account linked to Salesforce.")
        session_id = token_urlsafe(32)
        now = epoch_time()
        self._session_store.create(
            session_id,
            employee_id,
            now + self._session_ttl_seconds,
            OAuthTokens(
                email=email.strip(),
                record_id=record_id,
                access_token=access_token,
                refresh_token=refresh_token,
                expires_at=now + lifetime,
            ),
            now=now,
        )
        return session_id

    def authenticate(self, credential: str | None) -> str:
        """Resolve an opaque app session to its verified Zoho employee ID."""
        if not credential:
            raise PermissionError("Zoho sign-in is required")
        with timed_stage("zoho.session.resolve"):
            employee_id = self._session_store.resolve(credential, epoch_time())
        if employee_id is None:
            raise PermissionError("Zoho session is invalid or expired")
        self.get_access_token(employee_id)
        return employee_id

    def logout(self, session_id: str) -> None:
        """Invalidate the app session and remove its stored credentials."""
        self._session_store.delete(session_id)

    def logout_everywhere(self, session_id: str) -> None:
        if not self._session_store.delete_employee_sessions(session_id, epoch_time()):
            raise PermissionError("Zoho session is invalid or expired")

    def revoke_expired_sessions(self) -> None:
        self._session_store.revoke_expired(epoch_time(), self._revoke_refresh_token)

    def _revoke_refresh_token(self, tokens: OAuthTokens) -> bool:
        try:
            response = self._client.post(
                f"{self._accounts_url}/oauth/v2/token/revoke",
                data={"token": tokens.refresh_token},
                timeout=5.0,
            )
            # This endpoint returns 400 for an invalid or already revoked token.
            if response.status_code == 400:
                return True
            if response.status_code == 200:
                payload = response.json()
                if isinstance(payload, dict) and payload.get("status") == "success":
                    return True
            logger.warning("Zoho token revocation returned HTTP %s", response.status_code)
        except (httpx.HTTPError, ValueError):
            logger.warning("Zoho token revocation could not be completed")
        return False

    def get_access_token(self, employee_id: str) -> str:
        """Return a live Zoho access token, refreshing it when close to expiry."""
        return self._employee_tokens(employee_id, refresh=True).access_token

    def _employee_tokens(self, employee_id: str, *, refresh: bool = False) -> OAuthTokens:
        cache = _request_tokens.get()
        key = (self, employee_id)
        now = epoch_time()
        cached = cache.get(key) if cache is not None else None
        if cached is not None and (not refresh or cached.expires_at > now + 60):
            return cached
        with timed_stage("zoho.session.tokens"):
            tokens = self._session_store.tokens(
                employee_id, now, self._refresh if refresh else None
            )
        if cache is not None:
            cache[key] = tokens
        return tokens

    def _refresh(self, employee: OAuthTokens) -> OAuthTokens:
        with timed_stage("zoho.oauth.refresh"):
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
        refresh_token = token_data.get("refresh_token")
        return replace(
            employee,
            access_token=access_token,
            refresh_token=refresh_token
            if isinstance(refresh_token, str) and refresh_token
            else employee.refresh_token,
            expires_at=epoch_time() + lifetime,
        )

    def get_employee_email(self, employee_id: str) -> str:
        """Return the email verified during this employee's Zoho sign-in."""
        return self._employee_tokens(employee_id).email

    def get_employee_record_id(self, employee_id: str) -> str:
        """Return the Zoho People record ID verified during sign-in."""
        return self._employee_tokens(employee_id).record_id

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
