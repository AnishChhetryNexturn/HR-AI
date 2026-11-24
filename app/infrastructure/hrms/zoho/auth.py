import asyncio
import time

import httpx

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError


class ZohoAuthManager:
    """
    Manages Zoho OAuth access tokens.

    The refresh token is stored in environment configuration.
    The access token is cached in application memory.
    """

    def __init__(self):
        self.settings = get_settings()

        self._access_token: str | None = None
        self._expires_at: float = 0
        self._lock = asyncio.Lock()

    async def get_access_token(self) -> str:
        """
        Return a valid access token.

        Refreshes the token when it is missing or near expiry.
        """

        # Reuse the cached token if it is still valid.
        if self._access_token and time.monotonic() < self._expires_at:
            return self._access_token

        # Prevent multiple simultaneous refresh requests.
        async with self._lock:

            # Check again after acquiring the lock.
            if self._access_token and time.monotonic() < self._expires_at:
                return self._access_token

            return await self._refresh_access_token()

    async def _refresh_access_token(self) -> str:
        """
        Exchange the Zoho refresh token for a new access token.
        """

        token_url = (
            f"{self.settings.zoho_accounts_url.rstrip('/')}"
            "/oauth/v2/token"
        )

        payload = {
            "refresh_token": self.settings.zoho_refresh_token,
            "client_id": self.settings.zoho_client_id,
            "client_secret": self.settings.zoho_client_secret,
            "grant_type": "refresh_token",
        }

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.post(
                    token_url,
                    data=payload,
                )

                response.raise_for_status()
                token_data = response.json()

            access_token = token_data.get("access_token")
            expires_in = token_data.get("expires_in")

            if not access_token or not expires_in:
                raise AuthenticationError(
                    "Zoho did not return a valid access token."
                )

            # Cache the access token.
            self._access_token = access_token

            # Refresh 60 seconds before actual expiry.
            self._expires_at = (
                time.monotonic() + int(expires_in) - 60
            )

            return self._access_token

        except httpx.HTTPStatusError as exc:
            raise AuthenticationError(
                f"Zoho OAuth request failed with HTTP "
                f"status {exc.response.status_code}."
            ) from exc

        except httpx.RequestError as exc:
            raise AuthenticationError(
                "Could not connect to Zoho OAuth service."
            ) from exc

        except (ValueError, TypeError) as exc:
            raise AuthenticationError(
                "Invalid response received from Zoho OAuth service."
            ) from exc