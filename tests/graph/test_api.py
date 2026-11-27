from dataclasses import replace
from datetime import date, datetime, time, timedelta
from unittest.mock import Mock

from fastapi.testclient import TestClient

from hr_ai.container import build_container
from hr_ai.domain.entities.attendance import AttendanceEntry
from hr_ai.domain.entities.leave import LeaveRequest
from hr_ai.domain.entities.regularization import RegularizationRequest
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


def test_attendance_read_routes_remain_available_with_punch_writes_disabled() -> None:
    client = TestClient(create_app(build_container()))
    assert client.get("/attendance/today").json() == []
    assert client.get("/attendance").status_code == 200
    routes = client.get("/openapi.json").json()["paths"]
    assert "/attendance/check-in" not in routes
    assert "/attendance/check-out" not in routes
    assert "/attendance/regularization" in routes


def test_regularization_preview_and_confirm_require_unchanged_attendance() -> None:
    day = date(2025, 1, 2)
    repository = Mock()
    repository.get_entries.return_value = [
        AttendanceEntry(
            employee_id="E1001", attendance_date=day, check_in=datetime.combine(day, time(9))
        )
    ]
    repository.submit_regularization = Mock(
        return_value=RegularizationRequest(
            request_id="123", status="Waiting for approval", corrections={day: (time(9), time(17))}
        )
    )
    path = "/attendance/regularization"
    punch = {
        "worked_date": day.isoformat(),
        "missing_time": "17:00",
        "reason": "Forgot to check-out",
    }
    with TestClient(create_app(replace(build_container(), attendance_repo=repository))) as client:
        preview = client.post(f"{path}/preview", json=punch)
        assert preview.status_code == 200
        expected = preview.json()
        assert expected["check_in"] == "09:00:00"
        body = {"punch": punch, "expected": expected, "confirmed": False}
        assert client.post(path, json=body).status_code == 400
        body["confirmed"] = True
        repository.get_entries.return_value[0] = AttendanceEntry(
            employee_id="E1001", attendance_date=day, check_in=datetime.combine(day, time(10))
        )
        assert client.post(path, json=body).status_code == 409
        repository.submit_regularization.assert_not_called()
        body["expected"] = client.post(f"{path}/preview", json=punch).json()
        response = client.post(path, json=body)
        assert response.status_code == 201
        assert response.json()["request_id"] == "123"
        employee_id, corrections = repository.submit_regularization.call_args.args
        assert employee_id == "E1001"
        assert corrections[0].check_in == time(10)


def test_regularization_range_previews_selected_days_and_submits_one_request() -> None:
    first, second = date(2025, 1, 6), date(2025, 1, 8)
    repository = Mock()
    repository.get_entries.return_value = [
        AttendanceEntry(
            employee_id="E1001", attendance_date=day, check_in=datetime.combine(day, time(9))
        )
        for day in (first, second)
    ]
    repository.submit_regularization = Mock(
        return_value=RegularizationRequest(
            request_id="123",
            status="Waiting for approval",
            corrections={day: (time(9), time(17)) for day in (first, second)},
        )
    )
    draft = {
        "window": {"period": "Week", "start_date": "2025-01-05", "end_date": "2025-01-11"},
        "punches": [
            {
                "worked_date": day.isoformat(),
                "missing_time": "17:00",
                "reason": "Forgot to check-out",
            }
            for day in (second, first)
        ],
    }
    path = "/attendance/regularization/range"
    with TestClient(create_app(replace(build_container(), attendance_repo=repository))) as client:
        invalid = {**draft, "punches": draft["punches"] * 2}
        assert client.post(f"{path}/preview", json=invalid).status_code == 422
        repository.get_entries.assert_not_called()
        preview = client.post(f"{path}/preview", json=draft)
        assert preview.status_code == 200
        repository.get_entries.assert_called_once_with("E1001", first, second)
        expected = preview.json()
        assert [item["worked_date"] for item in expected] == [first.isoformat(), second.isoformat()]
        assert (
            client.post(
                path, json={**draft, "expected": expected[::-1], "confirmed": True}
            ).status_code
            == 409
        )
        repository.submit_regularization.assert_not_called()
        response = client.post(path, json={**draft, "expected": expected, "confirmed": True})
        assert response.status_code == 201
        assert response.json()["request_id"] == "123"
        args, kwargs = repository.submit_regularization.call_args
        assert args[0] == "E1001"
        assert [item.worked_date for item in args[1]] == [first, second]
        assert kwargs["window"].period == "Week"


def test_chat_regularization_previews_and_confirms_before_writing() -> None:
    day = date(2025, 1, 6)
    repository = Mock()
    repository.get_entries.return_value = [
        AttendanceEntry(
            employee_id="E1001", attendance_date=day, check_in=datetime.combine(day, time(9))
        )
    ]
    repository.submit_regularization = Mock(
        return_value=RegularizationRequest(
            request_id="123", status="Waiting for approval", corrections={day: (time(9), time(17))}
        )
    )
    punch = {
        "worked_date": day.isoformat(),
        "reason": "Forgot to check-out",
        "missing_time": "17:00",
    }
    draft = {
        "window": {"period": "Week", "start_date": "2025-01-05", "end_date": "2025-01-11"},
        "punches": [punch],
    }
    with TestClient(create_app(replace(build_container(), attendance_repo=repository))) as client:
        for mode in ("day", "range", "cancel"):
            thread = {"thread_id": f"regularization-{mode}"}
            message = (
                "can you apply regularization for me"
                if mode == "day"
                else "Apply for regularization"
            )
            start = client.post("/chat", json={**thread, "message": message})
            assert start.status_code == 200
            assert start.json()["interrupts"][0]["kind"] == "regularization_confirmation"
            if mode == "day":
                assert start.json()["response"].startswith("Yes, I can help")

            if mode == "cancel":
                payload = {"approved": False}
            elif mode == "day":
                preview = client.post("/attendance/regularization/preview", json=punch)
                assert preview.status_code == 200
                payload = {
                    "punch": punch,
                    "expected": preview.json(),
                    "approved": True,
                    "confirmed": True,
                }
            else:
                preview = client.post("/attendance/regularization/range/preview", json=draft)
                assert preview.status_code == 200
                payload = {**draft, "expected": preview.json(), "approved": True, "confirmed": True}
            repository.submit_regularization.assert_not_called()
            response = client.post("/chat", json={**thread, "resume_payload": payload})
            assert response.status_code == 200
            assert response.json()["interrupts"] == []
            if mode == "cancel":
                assert "No regularization request was submitted" in response.json()["response"]
                repository.submit_regularization.assert_not_called()
            else:
                assert "**123** was submitted and verified" in response.json()["response"]
                args, kwargs = repository.submit_regularization.call_args
                assert args[0] == "E1001"
                assert args[1][0].check_out == time(17)
                assert (kwargs["window"] is None) == (mode == "day")
                repository.submit_regularization.reset_mock()


def test_chat_regularization_remembers_date_and_clarifies_ambiguous_time() -> None:
    repository = Mock()
    repository.submit_regularization = Mock()
    thread = {"thread_id": "regularization-follow-up"}
    with TestClient(create_app(replace(build_container(), attendance_repo=repository))) as client:
        for message, expected in (
            ("I forgot to check out", "Which date"),
            ("2025-01-06", "actual check-out time"),
            ("5:30", "AM or PM"),
        ):
            response = client.post("/chat", json={**thread, "message": message})
            assert response.status_code == 200
            assert expected in response.json()["response"]
            assert response.json()["interrupts"] == []
        result = client.post("/chat", json={**thread, "message": "PM"}).json()
        assert result["interrupts"] == [
            {
                "kind": "regularization_confirmation",
                "draft": {
                    "worked_date": "2025-01-06",
                    "reason": "Forgot to check-out",
                    "missing_time": "17:30",
                },
            }
        ]
        repository.submit_regularization.assert_not_called()


def test_greeting_keeps_hr_request_and_confirmation_flow() -> None:
    with TestClient(create_app(build_container())) as client:
        for message in ("Hi, check my leave", "hi show me my leave balance"):
            result = client.post(
                "/chat", json={"thread_id": "greeting-balance", "message": message}
            ).json()
            assert result["intent"] == "leave_data"
            assert result["response"].startswith("Hi! **Your leave balances:**")
        thread = {"thread_id": "greeting-confirmation"}
        result = client.post(
            "/chat", json={**thread, "message": "Hello! Update my phone to +1-555-0155"}
        ).json()
        assert result["response"] == "Hello!"
        assert result["interrupts"][0]["kind"] == "profile_update_confirmation"
        cancelled = client.post("/chat", json={**thread, "resume_payload": {"approved": False}})
        assert cancelled.json()["response"] == "The profile update was not applied."


def test_empty_chat_welcome_matches_greeting_reply() -> None:
    with TestClient(create_app(build_container())) as client:
        welcome = client.get("/chat/welcome")
        assert welcome.status_code == 200
        response = client.post("/chat", json={"thread_id": "empty-chat-welcome", "message": "Hi"})
        assert response.status_code == 200
        assert welcome.json()["response"] == response.json()["response"]


def test_chat_attendance_status_reads_latest_punch_without_confirmation() -> None:
    repository = Mock()

    def entries(employee_id, day, _end):
        assert employee_id == "E1001"
        return [
            AttendanceEntry(
                employee_id=employee_id,
                attendance_date=day,
                check_in=datetime.combine(day, time(9)),
                check_out=datetime.combine(day, time(12)),
            ),
            AttendanceEntry(
                employee_id=employee_id,
                attendance_date=day,
                check_in=datetime.combine(day, time(13)),
            ),
        ]

    repository.get_entries.side_effect = entries
    with TestClient(create_app(replace(build_container(), attendance_repo=repository))) as client:
        body = {"thread_id": "attendance-status", "message": "Am I checked in?"}
        result = client.post("/chat", json=body).json()
        assert result["intent"] == "attendance_status"
        assert result["response"].startswith("Yes, you're **checked in**")
        assert "**13:00**" in result["response"]
        assert result["interrupts"] == []
        repository.get_entries.side_effect = lambda *args: entries(*args)[:1]
        checked_out = client.post("/chat", json=body).json()["response"]
        assert checked_out.startswith("No, you're **checked out**")
        assert "**12:00**" in checked_out
        repository.get_entries.side_effect = None
        repository.get_entries.return_value = []
        assert (
            "I don't see a recorded check-in or check-out"
            in client.post("/chat", json=body).json()["response"]
        )
    repository.record_punch.assert_not_called()


def test_chat_answers_capability_question_before_collecting_leave_details() -> None:
    with TestClient(create_app(build_container())) as client:
        result = client.post(
            "/chat",
            json={"thread_id": "leave-capability", "message": "can you apply a leave for me"},
        ).json()
        assert result["intent"] == "leave_request"
        assert result["response"].startswith("Yes, I can help you apply for leave.")
        assert "Which leave type and date(s)" in result["response"]
        assert not result["interrupts"]


def test_chat_regularization_history_reads_requests_without_opening_application() -> None:
    repository = Mock()
    repository.get_regularization_requests = Mock(
        side_effect=lambda _employee, _start, end: [
            RegularizationRequest(
                request_id="123", status="Approved", corrections={end: (time(9), time(17))}
            )
        ]
    )
    with TestClient(create_app(replace(build_container(), attendance_repo=repository))) as client:
        result = client.post(
            "/chat",
            json={
                "thread_id": "regularization-history",
                "message": "can you check my previous regularization requests",
            },
        ).json()
    assert "Request **123**" in result["response"]
    assert "**Approved**" in result["response"]
    assert result["interrupts"] == []
    repository.get_regularization_requests.assert_called_once()
    repository.submit_regularization.assert_not_called()


def test_request_status_follow_ups_stay_with_the_current_service() -> None:
    container = build_container()
    day = date(2025, 1, 6)
    attendance = Mock()
    attendance.get_regularization_requests = Mock(
        return_value=[
            RegularizationRequest(
                request_id=key, status=status, corrections={day: (time(9), time(17))}
            )
            for key, status in (("111", "Approved"), ("222", "Rejected"))
        ]
    )
    leave = Mock()
    leave.get_requests.return_value = [
        LeaveRequest(
            employee_id="E1001",
            leave_type="annual",
            start_date=day,
            end_date=day,
            requested_days=1,
            status=status,
        )
        for status in ("APPROVED", "WAITING_FOR_APPROVAL")
    ]
    app = create_app(replace(container, attendance_repo=attendance, leave_repo=leave))
    with TestClient(app) as client:

        def ask(message: str):
            return client.post(
                "/chat", json={"thread_id": "status-filter", "message": message}
            ).json()

        assert "Do you mean" in ask("only the rejected ones")["response"]
        assert "**111**" in ask("can you check my previous regularization requests")["response"]
        result = ask("show me only the rejected requests")
        assert "**222**" in result["response"] and "**111**" not in result["response"]
        assert result["interrupts"] == []
        assert "Approved" in ask("show my leave requests")["response"]
        result = ask("what about pending ones")
        assert "Waiting For Approval" in result["response"] and "Approved" not in result["response"]
        assert result["interrupts"] == []
    attendance.submit_regularization.assert_not_called()
    leave.create_request.assert_not_called()
