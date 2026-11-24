from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from hr_ai.infrastructure.auth.zoho_people_oauth import ZohoPeopleOAuthAuthenticator


def test_zoho_oauth_maps_account_refreshes_token_and_expires_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token_requests: list[dict[str, list[str]]] = []
    now = [1000.0]
    monkeypatch.setattr(
        "hr_ai.infrastructure.auth.zoho_people_oauth.time.monotonic",
        lambda: now[0],
    )

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/v2/token"):
            form = parse_qs(request.content.decode())
            token_requests.append(form)
            return httpx.Response(
                200,
                json={
                    "access_token": "access-token",
                    "refresh_token": "refresh-token",
                    "expires_in": 1 if len(token_requests) == 1 else 3600,
                },
            )
        if request.url.path.endswith("/oauth/user/info"):
            return httpx.Response(200, json={"Email": "alex@example.test"})
        if request.url.path.endswith("/api/forms/employee/getRecords"):
            return httpx.Response(
                200,
                json={
                    "response": {
                        "status": 0,
                        "result": [
                            {
                                "record-42": [
                                    {
                                        "EmailID": "alex@example.test",
                                        "EmployeeID": "E1001",
                                        "Zoho_ID": "record-42",
                                    }
                                ]
                            }
                        ],
                    }
                },
            )
        raise AssertionError(f"Unexpected Zoho request: {request.url.path}")

    client = httpx.Client(transport=httpx.MockTransport(respond))
    authenticator = ZohoPeopleOAuthAuthenticator(
        "client-id",
        "client-secret",
        "https://accounts.zoho.in",
        "https://people.zoho.in",
        "http://localhost:8000/auth/callback",
        "ZOHOPEOPLE.forms.READ",
        300,
        1,
        client=client,
    )
    authorization_url, state = authenticator.begin_login()
    query = parse_qs(urlparse(authorization_url).query)
    assert query["state"] == [state]
    assert query["access_type"] == ["offline"]

    session_id = authenticator.complete_login("grant-code", state)
    assert authenticator.authenticate(session_id) == "E1001"
    assert authenticator.get_employee_email("E1001") == "alex@example.test"
    assert authenticator.get_employee_record_id("E1001") == "record-42"
    assert token_requests[1]["grant_type"] == ["refresh_token"]
    assert token_requests[1]["refresh_token"] == ["refresh-token"]

    now[0] += 2
    with pytest.raises(PermissionError, match="session is invalid or expired"):
        authenticator.authenticate(session_id)
    authenticator.logout(session_id)
    client.close()


def test_zoho_oauth_rejects_replayed_or_unknown_state() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(200)))
    authenticator = ZohoPeopleOAuthAuthenticator(
        "client-id",
        "client-secret",
        "https://accounts.zoho.in",
        "https://people.zoho.in",
        "http://localhost:8000/auth/callback",
        "ZOHOPEOPLE.forms.READ",
        300,
        28800,
        client=client,
    )
    with pytest.raises(PermissionError, match="state is invalid"):
        authenticator.complete_login("grant-code", "not-a-state")
    client.close()
