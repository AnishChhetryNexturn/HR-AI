from typing import Any

import httpx

from app.core.config import get_settings
from app.core.exceptions import (
    AuthenticationError,
    ExternalServiceError,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from app.infrastructure.hrms.zoho.auth import ZohoAuthManager


class ZohoPeopleClient:
    def __init__(self, auth_manager: ZohoAuthManager | None = None, http_client: httpx.AsyncClient | None = None):
        self.settings = get_settings()
        self.auth_manager = auth_manager or ZohoAuthManager()

        self._http_client = http_client or httpx.AsyncClient(
            timeout=30.0
        )

        self._base_url = self.settings.zoho_api_domain.rstrip("/")

    async def request(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | list[Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> Any:
        """
        Send an authenticated request to Zoho People.

        Args:
            method: HTTP method, such as GET or POST.
            endpoint: API path, such as /people/api/...
            params: URL query parameters.
            json: JSON request body.
            data: Form-encoded request body.

        Returns:
            Parsed JSON response, or None for an empty response.
        """

        access_token = await self.auth_manager.get_access_token()

        url = f"{self._base_url}/{endpoint.lstrip('/')}"

        headers = {
            "Authorization": f"Zoho-oauthtoken {access_token}",
            "Accept": "application/json",
        }

        try:
            response = await self._http_client.request(
                method=method.upper(),
                url=url,
                headers=headers,
                params=params,
                json=json,
                data=data,
            )

        except httpx.TimeoutException as exc:
            raise ExternalServiceError(
                "Zoho People request timed out."
            ) from exc

        except httpx.RequestError as exc:
            raise ExternalServiceError(
                "Could not connect to Zoho People."
            ) from exc

        if response.status_code == 401:
            raise AuthenticationError(
                f"Zoho returned HTTP 401. Response: {response.text[:1000]}"
            )

        if response.status_code == 403:
            raise PermissionDeniedError(
                "Zoho denied permission for this operation."
            )

        if response.status_code == 404:
            raise ResourceNotFoundError(
                "The requested Zoho resource was not found."
            )

        if response.is_error:
            raise ExternalServiceError(
                f"Zoho People API returned HTTP {response.status_code}. "
                f"Response: {response.text[:1000]}"
            )

        if not response.content:
            return None

        try:
            return response.json()

        except ValueError as exc:
            raise ExternalServiceError(
                "Zoho People returned an invalid JSON response."
            ) from exc

    async def get(
        self,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        return await self.request(
            "GET",
            endpoint,
            params=params,
        )

    async def post(
        self,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | list[Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> Any:
        return await self.request(
            "POST",
            endpoint,
            params=params,
            json=json,
            data=data,
        )

    async def put(
        self,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | list[Any] | None = None,
        data: dict[str, Any] | None = None,
    ) -> Any:
        return await self.request(
            "PUT",
            endpoint,
            params=params,
            json=json,
            data=data,
        )

    async def delete(
        self,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        return await self.request(
            "DELETE",
            endpoint,
            params=params,
        )

    async def close(self) -> None:
        """Close the underlying HTTP connection pool."""

        await self._http_client.aclose()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        await self.close()
