"""Authenticated HTTP client for the Zoho People API."""

from typing import Protocol

import httpx

from hr_ai.domain.errors import IntegrationError, RequestRejectedError
from hr_ai.infrastructure.observability.timing import timed_stage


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
        result = self._request("GET", employee_id, path, params=params)
        if result is None:
            raise RuntimeError("Zoho People API returned an invalid response")
        return result

    def get_allowing_api_error_status(
        self,
        employee_id: str,
        path: str,
        params: dict[str, str] | None = None,
    ) -> dict[str, object]:
        """Read endpoints where a documented Zoho error code represents an empty result."""
        result = self._request(
            "GET",
            employee_id,
            path,
            params=params,
            allow_api_error_status=True,
        )
        if result is None:
            raise RuntimeError("Zoho People API returned an invalid response")
        return result

    def post(
        self,
        employee_id: str,
        path: str,
        data: dict[str, str] | None = None,
        *,
        params: dict[str, str] | None = None,
        allow_api_error_status: bool = False,
    ) -> dict[str, object]:
        """Send a form-encoded POST request as the authenticated employee."""
        result = self._request(
            "POST",
            employee_id,
            path,
            params=params,
            data=data,
            allow_api_error_status=allow_api_error_status,
        )
        if result is None:
            raise RuntimeError("Zoho People API returned an invalid response")
        return result

    # def post_allowing_non_object_success(
    #     self,
    #     employee_id: str,
    #     path: str,
    #     data: dict[str, str] | None = None,
    # ) -> dict[str, object] | None:
    #     """POST to Zoho endpoints that may acknowledge success without an object body."""
    #     return self._request(
    #         "POST",
    #         employee_id,
    #         path,
    #         data=data,
    #         allow_non_object_success=True,
    #     )

    def patch(
        self,
        employee_id: str,
        path: str,
        data: dict[str, str] | None = None,
    ) -> dict[str, object]:
        """Update a resource as the authenticated employee."""
        result = self._request("PATCH", employee_id, path, data=data)
        if result is None:
            raise RuntimeError("Zoho People API returned an invalid response")
        return result

    def download(
        self,
        employee_id: str,
        path: str,
        params: dict[str, str] | None = None,
    ) -> bytes:
        """Download a read-only file using the same signed-in employee token."""
        token = self.token_provider.get_access_token(employee_id)
        try:
            with timed_stage("zoho.people.download"):
                response = self._client.get(
                    f"{self._people_url}{path}",
                    params=params,
                    headers={"Authorization": f"Zoho-oauthtoken {token}"},
                )
                response.raise_for_status()
                return response.content
        except httpx.HTTPStatusError as exc:
            raise IntegrationError(
                f"Zoho People file download returned HTTP {exc.response.status_code}",
                provider_code=self._provider_error_code(exc.response),
                status_code=exc.response.status_code,
            ) from exc
        except httpx.RequestError as exc:
            raise IntegrationError(
                f"Zoho People file download failed ({type(exc).__name__})"
            ) from exc

    def _request(
        self,
        method: str,
        employee_id: str,
        path: str,
        params: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
        # allow_non_object_success: bool = False,
        allow_api_error_status: bool = False,
    ) -> dict[str, object] | None:
        token = self.token_provider.get_access_token(employee_id)
        try:
            with timed_stage(f"zoho.people.{method.lower()}"):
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
                f"for {method} {path}",
                provider_code=error_code,
                status_code=exc.response.status_code,
            ) from exc
        except httpx.RequestError as exc:
            raise IntegrationError(
                f"Zoho People API request failed ({type(exc).__name__}) for {method} {path}"
            ) from exc
        except ValueError as exc:
            raise RuntimeError("Zoho People API returned invalid JSON") from exc
        if not isinstance(payload, dict):
            # if allow_non_object_success:
            #     self._validate_non_object_status(payload)
            #     return None
            raise RuntimeError("Zoho People API returned an invalid response")
        result = {key: value for key, value in payload.items() if isinstance(key, str)}
        envelope = result.get("response")
        status = envelope.get("status") if isinstance(envelope, dict) else result.get("status")
        if status not in (None, 0, "0", "success"):
            if allow_api_error_status:
                return result
            error_code = self._provider_error_code(response)
            raise RequestRejectedError(
                f"Zoho People rejected the API request for {method} {path}",
                provider_code=error_code,
                status_code=(
                    403
                    if error_code in {"7037", "7038", "7039", "7040", "SECURITY_ERROR"}
                    else None
                ),
            )
        return result

    # @staticmethod
    # def _validate_non_object_status(payload: object) -> None:
    #     """Reject explicit API errors in list-shaped acknowledgement bodies."""
    #     if not isinstance(payload, list):
    #         return
    #     for item in payload:
    #         if not isinstance(item, dict):
    #             continue
    #         status = item.get("status")
    #         if status is not None and status not in (0, "0", "success"):
    #             raise RuntimeError("Zoho People rejected the API request")
    #         if item.get("error") or item.get("errorcode") or item.get("error_code"):
    #             raise RuntimeError("Zoho People rejected the API request")

    @staticmethod
    def _provider_error_code(response: httpx.Response) -> str | None:
        try:
            payload = response.json()
        except ValueError:
            return None
        pending = [payload]
        fallback_code = None
        security_error = False
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                for key, item in value.items():
                    if key.casefold() == "security_error" or (
                        key.casefold() in {"message", "error", "description"}
                        and isinstance(item, str)
                        and item.strip().casefold().startswith("permission denied")
                    ):
                        security_error = True
                    if key in {"code", "errorcode", "error_code"} and isinstance(item, str | int):
                        code = str(item)
                        safe_code = code.replace("_", "").replace("-", "")
                        if code.isascii() and len(code) <= 40 and safe_code.isalnum():
                            if code in {"7031", "7037", "7038", "7039", "7040"}:
                                return code
                            fallback_code = fallback_code or code
                    if isinstance(item, dict | list):
                        pending.append(item)
            elif isinstance(value, list):
                pending.extend(value)
        if security_error and (response.status_code != 403 or not fallback_code):
            return "SECURITY_ERROR"
        return fallback_code

    def close(self) -> None:
        """Close the HTTP client when this instance owns it."""
        if self._owns_client:
            self._client.close()
