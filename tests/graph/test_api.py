from datetime import date, timedelta
from unittest.mock import Mock

from fastapi.testclient import TestClient

from hr_ai.container import build_container
from hr_ai.domain.errors import ConflictError, IntegrationError
from hr_ai.infrastructure.auth.mock_oauth_login import MockOAuthLogin
from hr_ai.interfaces.api.main import create_app


def test_chat_endpoint_and_interrupt_resume() -> None:
    container = build_container()
    client = TestClient(create_app(container))
    assert client.get("/health").json() == {"status": "ok"}

    policy_response = client.post(
        "/chat",
        json={"thread_id": "api-policy-test", "message": "What is the medical leave policy?"},
    )
    assert policy_response.status_code == 200
    assert "ml_pl.md" in policy_response.json()["citations"]

    follow_up = client.post(
        "/chat",
        json={"thread_id": "api-policy-test", "message": "Hello"},
    )
    assert follow_up.status_code == 200
    assert follow_up.json()["citations"] == []
    history = client.app.state.graph.get_state(
        {"configurable": {"thread_id": "api-policy-test"}}
    ).values["conversation"]
    assert len(history) == 4
    router_prompt = next(
        prompt for role, prompt in reversed(container.llm.calls) if role == "router"
    )
    assert "What is the medical leave policy?" in router_prompt

    response = client.post(
        "/chat",
        json={"thread_id": "api-profile-test", "message": "update phone to +1-555-0155"},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["interrupts"][0]["kind"] == "profile_update_confirmation"
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-555-0101"

    resumed = client.post(
        "/chat",
        json={"thread_id": "api-profile-test", "resume_payload": {"approved": True}},
    )
    assert resumed.status_code == 200
    assert "Profile updated" in resumed.json()["response"]
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-555-0155"


def test_chat_refuses_to_resume_another_employees_thread() -> None:
    container = build_container()
    client = TestClient(create_app(container))
    client.post("/chat", json={"thread_id": "owned-thread", "message": "hello"})
    container.auth.employee_id = "E1002"
    response = client.post(
        "/chat",
        json={"thread_id": "owned-thread", "resume_payload": True},
    )
    assert response.status_code == 403


def test_browser_oauth_routes_validate_state_and_manage_http_only_cookies() -> None:
    container = build_container()
    container.oauth_login = MockOAuthLogin()
    client = TestClient(create_app(container))

    login = client.get("/auth/login", follow_redirects=False)
    assert login.status_code == 303
    state = client.cookies["hr_ai_oauth_state"]
    assert "httponly" in login.headers["set-cookie"].lower()

    invalid_callback = client.get(
        "/auth/callback",
        params={"code": "grant-code", "state": "not-the-cookie-state"},
        follow_redirects=False,
    )
    assert invalid_callback.status_code == 400

    callback = client.get(
        "/auth/callback",
        params={"code": "grant-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    assert callback.headers["location"] == "/"
    assert "hr_ai_session=" in callback.headers["set-cookie"]
    assert "httponly" in callback.headers["set-cookie"].lower()

    logout = client.post("/auth/logout")
    assert logout.status_code == 204
    assert "hr_ai_session=" in logout.headers["set-cookie"]


def test_external_service_failures_return_safe_diagnostics() -> None:
    container = build_container()
    client = TestClient(create_app(container))

    class FailingGraph:
        def get_state(self, _config: dict[str, object]) -> object:
            return type("Snapshot", (), {"values": {}})()

        def invoke(self, *_args: object, **_kwargs: object) -> object:
            raise IntegrationError(
                "Zoho People API returned HTTP 403 for GET /people/api/v3/leave-tracker/leaves",
                status_code=403,
            )

    client.app.state.graph = FailingGraph()
    response = client.post("/chat", json={"thread_id": "integration-error", "message": "hello"})

    assert response.status_code == 403
    assert response.json() == {
        "detail": (
            "You don't have permission to perform this action in Zoho People. "
            "Please contact your administrator."
        )
    }


def test_gemini_failures_return_provider_specific_diagnostics() -> None:
    container = build_container()
    client = TestClient(create_app(container))

    class FailingGraph:
        def get_state(self, _config: dict[str, object]) -> object:
            return type("Snapshot", (), {"values": {}})()

        def invoke(self, *_args: object, **_kwargs: object) -> object:
            raise IntegrationError(
                "Gemini request failed for role 'router' with HTTP 403",
                provider_code="gemini",
                status_code=403,
            )

    client.app.state.graph = FailingGraph()
    response = client.post("/chat", json={"thread_id": "gemini-error", "message": "hello"})

    assert response.status_code == 502
    assert "Gemini rejected the API key" in response.json()["detail"]


def test_demo_hr_read_apis() -> None:
    container = build_container()
    client = TestClient(create_app(container))

    webapp = client.get("/")
    assert webapp.status_code == 200
    assert "People Desk" in webapp.text
    assert client.get("/ready").json() == {"status": "ready"}

    profile = client.get("/me")
    assert profile.status_code == 200
    assert profile.json()["employee_id"] == "E1001"
    assert client.get("/auth/status").json() == {
        "login_required": False,
        "authenticated": True,
    }
    assert client.get("/payslip").status_code == 404
    assert client.get("/payslip/2026-10").status_code == 404
    assert client.get("/payroll/2026-09").status_code == 404
    assert client.get("/profile").json()["name"] == "Alex Morgan"

    balances = client.get("/leave/balances")
    assert balances.status_code == 200
    assert {item["leave_type"] for item in balances.json()} == {
        "bereavement",
        "personal",
        "compensatory_off",
        "annual",
        "optional_holiday",
    }
    assert {item["display_name"] for item in balances.json()} == {
        "Bereavement Leave",
        "Casual Leave",
        "Compensatory Off",
        "Earned Leave",
        "Optional Holiday",
    }
    assert client.get("/leave/balance/bereavement").json()["available_days"] == 0
    assert client.get("/leave/balance/medical").status_code == 404
    assert client.get("/leave/requests").json()[0]["leave_type"] == "annual"

    attendance = client.get("/attendance")
    assert attendance.status_code == 200
    assert attendance.json()["present_days"] == 21


def test_employee_can_submit_confirmed_leave_from_the_web_api() -> None:
    container = build_container()
    client = TestClient(create_app(container))
    start = date.today() + timedelta(days=7)
    leave = {
        "leave_type": "annual",
        "start_date": start.isoformat(),
        "end_date": start.isoformat(),
        "reason": "Personal time",
        "confirmed": False,
    }

    unconfirmed = client.post("/leave/requests", json=leave)
    assert unconfirmed.status_code == 400

    over_balance = {
        **leave,
        "end_date": (start + timedelta(days=30)).isoformat(),
        "confirmed": True,
    }
    assert client.post("/leave/requests", json=over_balance).status_code == 422

    leave["confirmed"] = True
    response = client.post("/leave/requests", json=leave)
    assert response.status_code == 201
    assert response.json()["leave_type"] == "annual"
    assert response.json()["requested_days"] == 1
    assert len(container.leave_repo.get_requests("E1001")) == 2


def test_duplicate_zoho_leave_is_returned_as_conflict() -> None:
    container = build_container()
    container.leave_repo.create_request = Mock(
        side_effect=ConflictError(
            "A leave request already exists for one or more of the selected dates. "
            "Review your leave requests before submitting again."
        )
    )
    client = TestClient(create_app(container))
    start = date.today() + timedelta(days=7)

    response = client.post(
        "/leave/requests",
        json={
            "leave_type": "annual",
            "start_date": start.isoformat(),
            "end_date": start.isoformat(),
            "confirmed": True,
        },
    )

    assert response.status_code == 409
    assert "already exists" in response.json()["detail"]


def test_leave_preview_and_status_include_chargeable_half_days() -> None:
    container = build_container()
    client = TestClient(create_app(container))
    today = date.today()
    days_until_friday = (4 - today.weekday()) % 7 or 7
    friday = today + timedelta(days=days_until_friday)
    if (friday - today).days < 7:
        friday += timedelta(days=7)
    container.leave_repo.get_holidays = Mock(return_value={friday + timedelta(days=3)})
    tuesday = friday + timedelta(days=4)
    request = {
        "leave_type": "annual",
        "start_date": friday.isoformat(),
        "end_date": tuesday.isoformat(),
        "days": [
            {
                "leave_date": friday.isoformat(),
                "duration": "half_day",
                "session": "first_half",
            },
            {"leave_date": (friday + timedelta(days=3)).isoformat(), "duration": "full_day"},
            {"leave_date": tuesday.isoformat(), "duration": "full_day"},
        ],
    }

    preview = client.post("/leave/requests/preview", json=request)

    assert preview.status_code == 200
    preview_body = preview.json()
    assert preview_body["requested_days"] == 1.5
    assert [day["leave_date"] for day in preview_body["days"]] == [
        friday.isoformat(),
        tuesday.isoformat(),
    ]

    submitted = client.post(
        "/leave/requests",
        json={**request, "expected_days": preview_body["days"], "confirmed": True},
    )
    assert submitted.status_code == 201
    assert submitted.json()["requested_days"] == 1.5
    status = client.get(f"/leave/requests/{submitted.json()['request_id']}")
    assert status.status_code == 200
    assert status.json()["status"] == "SUBMITTED"
    assert status.json()["days"] == preview_body["days"]


def test_leave_submission_requires_reconfirmation_when_holiday_calendar_changes() -> None:
    container = build_container()
    today = date.today()
    monday = today + timedelta(days=(7 - today.weekday()) % 7)
    if monday.weekday() != 0:
        monday += timedelta(days=(7 - monday.weekday()) % 7)
    if (monday - today).days < 7:
        monday += timedelta(days=7)
    tuesday, wednesday = monday + timedelta(days=1), monday + timedelta(days=2)
    container.leave_repo.get_holidays = Mock(side_effect=[{tuesday}, set()])
    client = TestClient(create_app(container))
    request = {
        "leave_type": "annual",
        "start_date": monday.isoformat(),
        "end_date": wednesday.isoformat(),
        "days": [
            {"leave_date": monday.isoformat(), "duration": "full_day"},
            {"leave_date": tuesday.isoformat(), "duration": "full_day"},
            {"leave_date": wednesday.isoformat(), "duration": "full_day"},
        ],
    }

    preview = client.post("/leave/requests/preview", json=request)
    assert preview.status_code == 200
    assert [day["leave_date"] for day in preview.json()["days"]] == [
        monday.isoformat(),
        wednesday.isoformat(),
    ]
    submitted = client.post(
        "/leave/requests",
        json={**request, "expected_days": preview.json()["days"], "confirmed": True},
    )
    assert submitted.status_code == 409
    assert "calendar changed" in submitted.json()["detail"]


def test_employee_can_check_in_and_out_through_the_web_api() -> None:
    client = TestClient(create_app(build_container()))
    location = {"latitude": 25.5941, "longitude": 85.1376, "accuracy": 10}
    confirmed = {"confirmed": True, "location": location}

    assert client.get("/attendance/today").json() == []
    assert (
        client.post(
            "/attendance/check-in",
            json={"confirmed": False, "location": location},
        ).status_code
        == 400
    )

    check_in = client.post("/attendance/check-in", json=confirmed)
    assert check_in.status_code == 200
    assert check_in.json()["check_in"] is not None
    assert client.post("/attendance/check-in", json=confirmed).status_code == 409

    check_out = client.post("/attendance/check-out", json=confirmed)
    assert check_out.status_code == 200
    assert check_out.json()["check_out"] is not None
    assert client.post("/attendance/check-out", json=confirmed).status_code == 409
