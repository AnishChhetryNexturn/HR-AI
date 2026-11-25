import httpx
import pytest

from app.infrastructure.hrms.zoho.client import ZohoPeopleClient


class FakeAuthManager:
    async def get_access_token(self):
        return "test_access_token"


@pytest.mark.asyncio
async def test_zoho_client_sends_authenticated_request():

    def mock_handler(request: httpx.Request):

        assert request.headers["Authorization"] == (
            "Zoho-oauthtoken test_access_token"
        )

        assert request.url.path == "/test/endpoint"

        return httpx.Response(
            200,
            json={"message": "Success"},
        )

    transport = httpx.MockTransport(mock_handler)

    mock_http_client = httpx.AsyncClient(
        transport=transport,
        base_url="https://example.com",
    )

    client = ZohoPeopleClient(
        auth_manager=FakeAuthManager(),
        http_client=mock_http_client,
    )

    try:
        result = await client.get("/test/endpoint")

        assert result == {"message": "Success"}

    finally:
        await client.close()
