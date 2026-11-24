from urllib.parse import parse_qs

import httpx
import pytest

from app.infrastructure.hrms.zoho.client import ZohoPeopleClient


class FakeAuthManager:
    async def get_access_token(self):
        return "fake-access-token"


@pytest.mark.asyncio
async def test_post_sends_parameters_as_form_encoded_body():
    captured = {}

    async def mock_handler(request):
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["headers"] = request.headers
        captured["body"] = await request.aread()

        return httpx.Response(
            200,
            json={"response": "success"},
        )

    http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(mock_handler)
    )

    client = ZohoPeopleClient(
        auth_manager=FakeAuthManager(),
        http_client=http_client,
    )

    params = {
        "dateFormat": "dd/MM/yyyy HH:mm:ss",
        "checkIn": "23/11/2026 09:30:45",
        "empId": "12345",
        "latitude": "25.5941",
        "longitude": "85.1376",
        "accuracy": "10.5",
        "altitude": "53.0",
        "location": "Patna",
    }

    try:
        result = await client.post(
            "/people/api/attendance",
            data=params,
        )

        assert result == {"response": "success"}
        assert captured["method"] == "POST"
        assert captured["url"].endswith("/people/api/attendance")

        # Parameters should be in the request body.
        assert parse_qs(
            captured["body"].decode()
        ) == {
            key: [value]
            for key, value in params.items()
        }

        # They should not be in the URL query string.
        assert not httpx.URL(captured["url"]).query

        assert "application/x-www-form-urlencoded" in (
            captured["headers"]["content-type"]
        )

    finally:
        await client.close()