"""Authenticated HTTP client for the Zoho People API."""

from typing import Protocol

import httpx

from hr_ai.domain.errors import IntegrationError


class ZohoTokenProvider(Protocol):
    """Provide an employee-scoped access token and Zoho identifiers."""

    def get_access_token(self, employee_id: str) -> str: ...

    def get_employee_email(self, employee_id: str) -> str: ...

    def get_employee_record_id(self, employee_id: str) -> str: ...


class ZohoPeopleClient:
    """Issue Zoho People requests with the signed-in employee's access token."""

    def __init__(
        self,
        token_provider: ZohoTokenProvider,
        people_url: str,
        client: httpx.Client | None = None,
    ) -> None:
        if not people_url.strip():
            raise ValueError("Zoho People API URL must not be empty")
        self.token_provider = token_provider
        self._people_url = people_url.rstrip("/")
        self._client = client or httpx.Client(timeout=20.0)
        self._owns_client = client is None

    def get(
        self,
        employee_id: str,
        path: str,
        params: dict[str, str] | None = None,
    ) -> dict[str, object]:
        """Send a GET request as the authenticated employee."""
        return self._request("GET", employee_id, path, params=params)

    def post(
        self,
        employee_id: str,
        path: str,
        data: dict[str, str] | None = None,
    ) -> dict[str, object]:
        """Send a form-encoded POST request as the authenticated employee."""
        return self._request("POST", employee_id, path, data=data)

    def _request(
        self,
        method: str,
        employee_id: str,
        path: str,
        params: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
    ) -> dict[str, object]:
        token = self.token_provider.get_access_token(employee_id)
        try:
            response = self._client.request(
                method,
                f"{self._people_url}{path}",
                params=params,
                data=data,
                headers={"Authorization": f"Zoho-oauthtoken {token}"},
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            error_code = self._provider_error_code(exc.response)
            code_hint = f" (Zoho code {error_code})" if error_code else ""
            raise IntegrationError(
                f"Zoho People API returned HTTP {exc.response.status_code}{code_hint} "
                f"for {method} {path}"
            ) from exc
        except httpx.RequestError as exc:
            raise IntegrationError(
                f"Zoho People API request failed ({type(exc).__name__}) for {method} {path}"
            ) from exc
        except ValueError as exc:
            raise RuntimeError("Zoho People API returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("Zoho People API returned an invalid response")
        result = {key: value for key, value in payload.items() if isinstance(key, str)}
        envelope = result.get("response")
        status = envelope.get("status") if isinstance(envelope, dict) else result.get("status")
        if status not in (None, 0, "0", "success"):
            raise RuntimeError("Zoho People rejected the API request")
        return result

    @staticmethod
    def _provider_error_code(response: httpx.Response) -> str | None:
        try:
            payload = response.json()
        except ValueError:
            return None
        pending = [payload]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in {"code", "error_code"} and isinstance(item, str | int):
                        code = str(item)
                        safe_code = code.replace("_", "").replace("-", "")
                        if code.isascii() and len(code) <= 40 and safe_code.isalnum():
                            return code
                    if isinstance(item, dict | list):
                        pending.append(item)
            elif isinstance(value, list):
                pending.extend(value)
        return None

    def close(self) -> None:
        """Close the HTTP client when this instance owns it."""
        if self._owns_client:
            self._client.close()
