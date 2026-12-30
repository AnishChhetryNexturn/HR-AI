import logging
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from hr_ai.container import build_container
from hr_ai.domain.entities.attendance import AttendanceEntry
from hr_ai.domain.entities.holiday import Holiday
from hr_ai.domain.entities.leave import LeaveBalance, LeaveRequest
from hr_ai.domain.entities.regularization import RegularizationRequest
from hr_ai.domain.errors import ConflictError, IntegrationError, NotFoundError
from hr_ai.infrastructure.auth.mock_oauth_login import MockOAuthLogin
from hr_ai.infrastructure.llm.fake_llm import FakeLLM
from hr_ai.interfaces.api.main import create_app


def test_profile_write_failure_clears_confirmation_for_every_editable_field() -> None:
    container = build_container()
    repository = Mock(wraps=container.employee_repo)
    with TestClient(create_app(replace(container, employee_repo=repository))) as client:
        for field, value in (
            ("phone", "+1-202-555-0199"),
            ("address", "12 Cedar Lane"),
            ("work phone number", "+1-202-555-0188"),
        ):
            thread = {"thread_id": f"denied-{field}"}
            repository.update_profile.side_effect = IntegrationError(
                "Zoho rejected the write", status_code=403, provider_code="7039"
            )
            reply = client.post(
                "/chat", json={**thread, "message": f"Update my {field} to {value}"}
            ).json()
            assert reply["interrupts"][0]["kind"] == "profile_update_confirmation"
            result = client.post("/chat", json={**thread, "resume_payload": {"approved": True}})
            assert result.status_code == 200
            assert "doesn't have permission" in result.json()["response"]
            assert not result.json()["interrupts"]
            follow_up = client.post("/chat", json={**thread, "message": "Apply my leave"}).json()
            assert follow_up["intent"] == "leave_request"
            assert "leave type" in follow_up["response"]
            stale = client.post("/chat", json={**thread, "resume_payload": {"approved": True}})
            assert stale.status_code == 409
    assert repository.update_profile.call_count == 3


def test_leave_cancellation_requires_reason_before_resuming() -> None:
    container = build_container()
    day = date.today() + timedelta(days=30)
    leave = LeaveRequest(
        employee_id="E1001",
        request_id="123456",
        leave_type="earned",
        start_date=day,
        end_date=day,
        requested_days=1,
        status="APPROVED",
    )
    repository = Mock(wraps=container.leave_repo)
    repository.get_requests.return_value = [leave]
    repository.cancel_request.return_value = leave.model_copy(update={"status": "CANCELLED"})
    with TestClient(create_app(replace(container, leave_repo=repository))) as client:
        thread = {"thread_id": "leave-cancellation-reason"}
        preview = client.post("/chat", json={**thread, "message": "Cancel my leave"})
        assert preview.json()["interrupts"][0]["reason_required"] is True
        missing = client.post(
            "/chat", json={**thread, "resume_payload": {"approved": True, "reason": "  "}}
        )
        assert missing.status_code == 422
        repository.cancel_request.assert_not_called()
        result = client.post(
            "/chat",
            json={**thread, "resume_payload": {"approved": True, "reason": " Plans changed "}},
        )
        assert result.status_code == 200
        assert "was cancelled" in result.json()["response"]
        repository.cancel_request.assert_called_once_with("E1001", "123456", reason="Plans changed")


def test_chat_endpoint_and_interrupt_resume(zoho_policy_catalog) -> None:
    container = zoho_policy_catalog(build_container(), imported=True)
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
        json={"thread_id": "api-profile-test", "message": "update phone to +1-202-555-0155"},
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
    assert "Personal mobile number updated" in resumed.json()["response"]
    assert "**Previous**" in resumed.json()["response"]
    assert "**Updated**" in resumed.json()["response"]
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-202-555-0155"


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


@pytest.mark.parametrize("typed", [False, True])
def test_restart_deletes_owned_chat_checkpoints(typed: bool) -> None:
    container = build_container()
    client = TestClient(create_app(container))
    thread_id = "chat-to-restart"
    config = {"configurable": {"thread_id": thread_id}}
    assert client.post("/chat", json={"thread_id": thread_id, "message": "Hello"}).is_success
    assert list(container.checkpointer.list(config))

    path = "/chat" if typed else "/chat/restart"
    body = {"thread_id": thread_id, **({"message": "restart chat"} if typed else {})}
    container.auth.employee_id = "E1002"
    assert client.post(path, json=body).status_code == 403
    assert list(container.checkpointer.list(config))

    container.auth.employee_id = "E1001"
    restarted = client.post(path, json=body)
    assert restarted.status_code == 200
    assert restarted.json()["thread_id"] != thread_id
    assert not list(container.checkpointer.list(config))


def test_browser_oauth_routes_validate_state_and_manage_http_only_cookies() -> None:
    container = build_container()
    container.settings.zoho["home_url"] = "http://localhost:3000"
    container.oauth_login = MockOAuthLogin()
    client = TestClient(create_app(container), base_url="http://localhost:3000")

    login = client.get("/auth/login", follow_redirects=False)
    assert login.status_code == 303
    state = client.cookies["hr_ai_oauth_state"]
    assert "httponly" in login.headers["set-cookie"].lower()

    invalid_callback = client.get(
        "http://localhost:8000/auth/zoho/callback",
        params={"code": "grant-code", "state": "not-the-cookie-state"},
        follow_redirects=False,
    )
    assert invalid_callback.status_code == 400

    callback = client.get(
        "http://localhost:8000/auth/zoho/callback",
        params={"code": "grant-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    assert callback.headers["location"] == "http://localhost:3000"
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
            return type("Snapshot", (), {"values": {}, "tasks": ()})()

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


def test_zoho_unauthorized_diagnostic_mentions_scopes() -> None:
    container = build_container()
    client = TestClient(create_app(container))

    class FailingGraph:
        def get_state(self, _config: dict[str, object]) -> object:
            return type("Snapshot", (), {"values": {}, "tasks": ()})()

        def invoke(self, *_args: object, **_kwargs: object) -> object:
            raise IntegrationError("Zoho returned HTTP 401", status_code=401)

    client.app.state.graph = FailingGraph()
    response = client.post("/chat", json={"thread_id": "unauthorized", "message": "hello"})

    assert response.status_code == 401
    assert "required Zoho People API scopes" in response.json()["detail"]


@pytest.mark.parametrize(
    ("provider_status", "message"),
    [
        (403, "Gemini rejected the API key"),
        (429, "The AI assistant is busy right now. Please try again in a moment."),
        (503, "The AI assistant is temporarily unavailable. Please try again in a moment."),
        (None, "The AI assistant is temporarily unavailable. Please try again in a moment."),
    ],
)
def test_gemini_failures_return_actionable_messages(provider_status, message, caplog) -> None:
    container = build_container()
    client = TestClient(create_app(container))

    class FailingGraph:
        def get_state(self, _config: dict[str, object]) -> object:
            return type("Snapshot", (), {"values": {}, "tasks": ()})()

        def invoke(self, *_args: object, **_kwargs: object) -> object:
            raise IntegrationError(
                f"Gemini failure for role 'answer', provider status: {provider_status}",
                provider_code="gemini",
                status_code=provider_status,
            )

    client.app.state.graph = FailingGraph()
    response = client.post("/chat", json={"thread_id": "gemini-error", "message": "hello"})

    assert response.status_code == 502
    assert message in response.json()["detail"]
    assert f"role 'answer', provider status: {provider_status}" in caplog.text


@pytest.mark.parametrize("router_result", ["not valid JSON", '{"operation":"out_of_scope"}', None])
@pytest.mark.parametrize("message", ["Show my leave balance", "Can you handle that thing?"])
def test_chat_uses_at_most_one_model_routing_call(router_result, message) -> None:
    container = build_container()
    container.settings.adapters["llm_provider"] = "gemini"
    model = Mock()
    if router_result is None:
        model.generate.side_effect = IntegrationError(
            "Provider unavailable", provider_code="gemini"
        )
    else:
        model.generate.return_value = router_result
    container.llm = model
    with TestClient(create_app(container)) as client:
        result = client.post("/chat", json={"thread_id": "one-router-call", "message": message})
    assert result.status_code == 200
    model.generate.assert_called_once()
    assert model.generate.call_args.args[0] == "router"
    body = result.json()
    assert not body["interrupts"]
    if message == "Show my leave balance":
        assert body["intent"] == "leave_data"
        assert "leave balances" in body["response"]
    else:
        assert body["intent"] == "out_of_scope"
        assert ("rephrase" if router_result != '{"operation":"out_of_scope"}' else "support") in (
            body["response"]
        )


@pytest.mark.parametrize("enabled", [True, False])
def test_chat_latency_logs_are_opt_in_and_correlated(enabled, caplog) -> None:
    container = build_container()
    container.settings.logging["latency"] = enabled
    logger = "hr_ai.infrastructure.observability.timing"
    with caplog.at_level(logging.INFO, logger=logger), TestClient(create_app(container)) as client:
        response = client.post(
            "/chat", json={"thread_id": "private-thread-name", "message": "Show my leave balance"}
        )
    assert response.status_code == 200
    records = [record for record in caplog.records if record.name == logger]
    if not enabled:
        assert not records
        return
    messages = [record.getMessage() for record in records]
    assert len({message.split()[1] for message in messages}) == 1
    for stage in (
        "chat.authentication",
        "chat.checkpoint.read_before",
        "chat.workflow.run",
        "chat.checkpoint.read_after",
        "chat.total",
    ):
        assert any(f"stage={stage} duration_ms=" in message for message in messages)
    assert all("private-thread-name" not in message for message in messages)
    assert all(
        "Show my leave balance" not in message and "E1001" not in message for message in messages
    )


def test_demo_hr_read_apis() -> None:
    container = build_container()
    client = TestClient(create_app(container))

    webapp = client.get("/")
    assert webapp.status_code == 200
    assert "<title>NexHR</title>" in webapp.text
    assert client.get("/ready").json() == {"status": "ready"}

    profile = client.get("/me")
    assert profile.status_code == 200
    assert profile.json()["employee_id"] == "E1001"
    assert client.get("/auth/status").json() == {
        "login_required": False,
        "authenticated": True,
        "employee_id": "E1001",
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


def test_leave_balances_skip_unavailable_leave_types() -> None:
    container = build_container()
    repository = container.leave_repo

    def balance(employee_id: str, leave_type: str):
        if leave_type == "personal":
            raise NotFoundError("This leave type is unavailable")
        return repository.get_balance(employee_id, leave_type)

    with TestClient(create_app(replace(container, leave_repo=Mock(get_balance=balance)))) as client:
        response = client.get("/leave/balances")
        assert response.status_code == 200
        assert {item["leave_type"] for item in response.json()} == {
            "annual",
            "bereavement",
            "compensatory_off",
            "optional_holiday",
        }
        assert client.get("/leave/balance/personal").status_code == 404


def test_policy_file_inventory_returns_supported_metadata(zoho_policy_catalog) -> None:
    client = TestClient(create_app(zoho_policy_catalog(build_container())))

    response = client.get("/policies/documents")

    assert response.status_code == 200
    documents = response.json()
    assert {document["name"] for document in documents} == {"ml_pl.md", "conduct.txt", "leave.md"}
    assert all(document["supported"] is True for document in documents)
    assert all(document["importable"] is True for document in documents)


def test_confirmed_policy_sync_reports_files_imported(zoho_policy_catalog) -> None:
    client = TestClient(create_app(zoho_policy_catalog(build_container())))

    response = client.post("/policies/sync", json={"confirmed": True})

    assert response.status_code == 200
    assert response.json() == {
        "synchronized": 3,
        "documents": ["ml_pl.md", "conduct.txt", "leave.md"],
    }


def test_confirmed_policy_sync_imports_only_selected_files(zoho_policy_catalog) -> None:
    client = TestClient(create_app(zoho_policy_catalog(build_container())))

    response = client.post(
        "/policies/sync",
        json={"confirmed": True, "document_ids": ["leave"]},
    )

    assert response.status_code == 200
    assert response.json() == {"synchronized": 1, "documents": ["leave.md"]}


def test_employee_can_submit_confirmed_leave_from_the_web_api() -> None:
    container = build_container()
    client = TestClient(create_app(container))
    start = date.today() + timedelta(days=1)
    while start.weekday() >= 5:
        start += timedelta(days=1)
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
    while start.weekday() >= 5:
        start += timedelta(days=1)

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


def test_leave_preview_and_status_keep_requested_days() -> None:
    container = build_container()
    client = TestClient(create_app(container))
    today = date.today()
    days_until_friday = (4 - today.weekday()) % 7 or 7
    friday = today + timedelta(days=days_until_friday)
    if (friday - today).days < 7:
        friday += timedelta(days=7)
    while any(
        existing.start_date <= friday + timedelta(days=4) and existing.end_date >= friday
        for existing in container.leave_repo.get_requests("E1001")
    ):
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
    assert preview_body["requested_days"] == 2.5
    container.leave_repo.get_holidays.assert_not_called()
    assert [day["leave_date"] for day in preview_body["days"]] == [
        friday.isoformat(),
        (friday + timedelta(days=3)).isoformat(),
        tuesday.isoformat(),
    ]

    submitted = client.post(
        "/leave/requests",
        json={**request, "expected_days": preview_body["days"], "confirmed": True},
    )
    assert submitted.status_code == 201
    assert submitted.json()["requested_days"] == 2.5
    status = client.get(f"/leave/requests/{submitted.json()['request_id']}")
    assert status.status_code == 200
    assert status.json()["status"] == "SUBMITTED"
    assert status.json()["days"] == preview_body["days"]


def test_leave_submission_requires_reconfirmation_when_selected_dates_change() -> None:
    container = build_container()
    today = date.today()
    monday = today + timedelta(days=(7 - today.weekday()) % 7)
    if monday.weekday() != 0:
        monday += timedelta(days=(7 - monday.weekday()) % 7)
    if (monday - today).days < 7:
        monday += timedelta(days=7)
    tuesday, wednesday = monday + timedelta(days=1), monday + timedelta(days=2)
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
        tuesday.isoformat(),
        wednesday.isoformat(),
    ]
    submitted = client.post(
        "/leave/requests",
        json={**request, "expected_days": preview.json()["days"][:2], "confirmed": True},
    )
    assert submitted.status_code == 409
    assert "dates changed" in submitted.json()["detail"]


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


@pytest.mark.parametrize("both", [False, True])
def test_regularization_can_correct_already_recorded_punches(both: bool) -> None:
    day = date(2025, 1, 2)
    repository = Mock()
    repository.get_entries.return_value = [
        AttendanceEntry(
            employee_id="E1001",
            attendance_date=day,
            check_in=datetime.combine(day, time(9)),
            check_out=datetime.combine(day, time(16)),
        )
    ]
    expected_in = time(10) if both else time(9)
    repository.submit_regularization = Mock(
        return_value=RegularizationRequest(
            request_id="123",
            status="Waiting for approval",
            corrections={day: (expected_in, time(17))},
        )
    )
    punch = {
        "worked_date": day.isoformat(),
        "reason": "Forgot to check-out",
        "missing_time": "10:00" if both else "17:00",
        **({"check_out_time": "17:00"} if both else {}),
    }
    container = replace(build_container(), attendance_repo=repository)
    with TestClient(create_app(container)) as client:
        preview = client.post("/attendance/regularization/preview", json=punch)
        assert preview.status_code == 200
        expected = preview.json()
        response = client.post(
            "/attendance/regularization",
            json={"punch": punch, "expected": expected, "confirmed": True},
        )
        assert response.status_code == 201
    correction = repository.submit_regularization.call_args.args[1][0]
    assert (correction.check_in, correction.check_out) == (expected_in, time(17))
    if both:
        repository.get_entries.assert_not_called()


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
    repository.get_regularization_request = Mock(
        return_value=RegularizationRequest(
            request_id="123", status="Approved", corrections={day: (time(9), time(17))}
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
                "ok can you apply regularization as well?"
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
                status = client.post(
                    "/chat", json={**thread, "message": "check the approval for this request"}
                ).json()
                assert status["intent"] == "request_status"
                assert (
                    status["response"]
                    == "Regularization request **123** is currently **Approved**."
                )
                assert not status["interrupts"]
                repository.get_regularization_request.assert_called_with("E1001", "123")
                repository.submit_regularization.assert_not_called()


def test_chat_regularization_remembers_date_and_clarifies_ambiguous_time() -> None:
    repository = Mock()
    day = date(2025, 1, 6)
    repository.get_entries.return_value = [
        AttendanceEntry(
            employee_id="E1001", attendance_date=day, check_in=datetime.combine(day, time(9))
        )
    ]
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
        preview = result["interrupts"][0]
        assert preview["kind"] == "regularization_preview_confirmation"
        assert preview["expected"]["worked_date"] == "2025-01-06"
        assert preview["expected"]["check_in"] == "09:00:00"
        assert preview["expected"]["check_out"] == "17:30:00"
        repository.submit_regularization.assert_not_called()


def test_chat_balance_does_not_substitute_earned_leave_for_annual_leave() -> None:
    container = build_container()
    container.settings.adapters["leave_repo"] = "zoho_people"
    with TestClient(create_app(container)) as client:
        for leave_type, expected in (
            ("annual", "**Annual Leave** isn't listed as a leave type for your account."),
            ("earned", "Earned Leave: **12 days available**"),
        ):
            result = client.post(
                "/chat",
                json={
                    "thread_id": "named-balance",
                    "message": f"How much {leave_type} leave do I have?",
                },
            )
            assert result.status_code == 200
            assert expected in result.json()["response"]


def test_profile_update_guides_field_choice_and_collects_phone_number() -> None:
    container = build_container()
    with TestClient(create_app(container)) as client:
        thread = {"thread_id": "profile-field-follow-up"}
        reply = client.post("/chat", json={**thread, "message": "Update my job title"}).json()
        for label in ("**personal mobile number**", "**permanent address**", "**nickname**"):
            assert label in reply["response"]
        assert "**emergency contact**" not in reply["response"]
        assert "depends on your profile and permissions" in reply["response"]
        assert not reply["interrupts"]

        for message in ("phone number", "update my phone number"):
            reply = client.post("/chat", json={**thread, "message": message}).json()
            assert reply["response"] == "What is your new **personal mobile number**?"
            assert not reply["interrupts"]

        original = container.employee_repo.get_employee("E1001").attributes["phone"]
        reply = client.post("/chat", json={**thread, "message": "+1-202-555-0199"}).json()
        assert reply["interrupts"][0]["changes"] == {"phone": "+1-202-555-0199"}
        assert container.employee_repo.get_employee("E1001").attributes["phone"] == original


def test_profile_contact_format_is_validated_before_confirmation() -> None:
    with TestClient(create_app(build_container())) as client:
        for field, bad_values, good_value in (
            (
                "personal mobile number",
                ["1", "+01234567890", "1234567890123456"],
                "+91 98765 43210",
            ),
            ("work phone number", ["123", "(202 555-0123", "202--555-0123"], "(202) 555-0123"),
            (
                "personal email address",
                ["a..b@example.test", "a@-example.test", "a@x.123"],
                "a+b@example.test",
            ),
        ):
            thread = {"thread_id": f"format-{field}"}
            for value in bad_values:
                result = client.post(
                    "/chat", json={**thread, "message": f"Update my {field} to {value}"}
                ).json()
                assert "Enter a valid" in result["response"]
                assert not result["interrupts"]
            result = client.post("/chat", json={**thread, "message": good_value}).json()
            assert result["interrupts"][0]["kind"] == "profile_update_confirmation"


def test_verified_zoho_profile_fields_can_be_previewed() -> None:
    container = build_container()
    container.settings.adapters["employee_repo"] = "zoho_people"
    with TestClient(create_app(container)) as client:
        denied = client.post(
            "/chat",
            json={"thread_id": "removed-field", "message": "Update my emergency contact to Sam"},
        ).json()
        assert "don't have permission" in denied["response"]
        assert not denied["interrupts"]
        for field in ("present address", "permanent address"):
            reply = client.post(
                "/chat",
                json={"thread_id": f"address-{field}", "message": f"Update my {field} to Ara"},
            ).json()
            assert "Address line 1" in reply["response"]
            assert not reply["interrupts"]
            address = (
                "Address line 1: 12 Oak Lane; City: Ara; Country: India; "
                "State or province: Bihar; Postal code: 802301"
            )
            reply = client.post(
                "/chat", json={"thread_id": f"address-{field}", "message": address}
            ).json()
            assert reply["interrupts"][0]["kind"] == "profile_update_confirmation"
        for field, key, label, value in (
            ("Nick name", "nickname", "Nick_Name", "Sam"),
            ("Work Phone Number", "work_phone", "Work_phone", "+1-202-555-0100"),
            ("Personal Mobile Number", "phone", "Mobile", "+1-202-555-0101"),
            ("Personal email ID", "personal_email", "personal_email_id", "name@example.test"),
        ):
            assert container.settings.zoho["profile_update_fields"][key] == label
            assert container.settings.zoho["employee_fields"][key] == label
            thread = {"thread_id": f"update-{key}"}
            reply = client.post(
                "/chat", json={**thread, "message": f"Update my {field} to {value}"}
            ).json()
            assert reply["interrupts"][0]["changes"] == {key: value}
            result = client.post("/chat", json={**thread, "resume_payload": {"approved": True}})
            assert result.status_code == 200
            assert "updated**" in result.json()["response"]
            assert "**Previous**" in result.json()["response"]
            assert value in result.json()["response"]
            assert container.employee_repo.get_employee("E1001").attributes[key] == value
        profile = client.get("/me").json()
        assert profile["attributes"]["personal_email"] == "name@example.test"
        assert profile["email"] != profile["attributes"]["personal_email"]
        summary = client.post(
            "/chat", json={"thread_id": "profile-personal-email", "message": "Show my profile"}
        ).json()
        assert "**Personal email address** · name@example.test" in summary["response"]
        assert "**Work email**" in summary["response"]


def test_profile_update_answers_with_only_zoho_mapped_editable_fields() -> None:
    container = build_container()
    container.settings.adapters["employee_repo"] = "zoho_people"
    container.settings.zoho["profile_update_fields"] = {"phone": "Mobile", "email": "Email"}
    container.settings.adapters["llm_provider"] = "gemini"
    model = FakeLLM()
    container.llm = model
    employee = container.employee_repo.get_employee("E1001")
    with TestClient(create_app(container)) as client:
        thread = {"thread_id": "profile-update-permissions"}
        for message, fields, denied in (
            (
                "what all details can you update on my profile",
                '{"operation":"profile.editable_fields"}',
                False,
            ),
            (
                "Could you update my address to 12 Oak Lane?",
                '{"operation":"profile.update","field":"address","value":"12 Oak Lane"}',
                True,
            ),
            (
                "Change work email to new@example.test",
                '{"operation":"profile.update","field":"work email","value":"new@example.test"}',
                True,
            ),
        ):
            model.scripted["router"] = fields
            reply = client.post("/chat", json={**thread, "message": message}).json()
            assert reply["intent"] == "profile_update"
            assert ("don't have permission" in reply["response"]) is denied
            assert "**personal mobile number**" in reply["response"]
            assert "**permanent address**" not in reply["response"]
            assert employee.email not in reply["response"]
            assert not reply["interrupts"]
    assert len(model.calls) == 3
    assert container.employee_repo.get_employee("E1001") == employee


def test_chat_profile_lookup_uses_signed_in_employee_and_gemini_field() -> None:
    container = build_container()
    employee = container.employee_repo.get_employee("E1001")
    container.settings.adapters["llm_provider"] = "gemini"
    model = FakeLLM({"router": '{"operation":"profile.read"}'})
    container.llm = model
    with TestClient(create_app(container)) as client:
        thread = {"thread_id": "profile-lookup"}
        result = client.post(
            "/chat", json={**thread, "message": "what all profile details you have"}
        ).json()
        assert result["intent"] == "profile_lookup"
        assert employee.name in result["response"]
        assert employee.email in result["response"]
        assert not result["interrupts"]
        assert len(model.calls) == 1
        model.scripted["router"] = '{"operation":"profile.read","field":"department"}'

        result = client.post(
            "/chat", json={**thread, "message": "Which team am I assigned to?"}
        ).json()
        assert result["intent"] == "profile_lookup"
        assert employee.department in result["response"]
        assert employee.email not in result["response"]
        assert not result["interrupts"]
        assert employee.email not in model.calls[0][1]
        assert container.employee_repo.get_employee("E1001") == employee


def test_configured_chat_prompts_fall_back_after_gemini_abstains() -> None:
    container = build_container()
    container.settings.adapters["llm_provider"] = "gemini"
    model = FakeLLM({"router": '{"operation":"out_of_scope"}'})
    container.llm = model
    with TestClient(create_app(container)) as client:
        for message, intent in (
            ("Apply my leave", "leave_request"),
            ("How much leave do I have?", "leave_data"),
            ("How much annual leave do I have?", "leave_data"),
            ("Check my leave", "leave_data"),
            ("Show my leave requests", "leave_data"),
            ("Show my attendance status", "attendance_status"),
            ("Apply for regularization", "attendance_regularization"),
            ("Update my phone number", "profile_update"),
        ):
            result = client.post(
                "/chat", json={"thread_id": f"direct-{message}", "message": message}
            ).json()
            assert result["intent"] == intent
            if intent == "leave_request":
                assert "leave type" in result["response"]
                assert "date" in result["response"]
                assert not result["interrupts"]
    assert len(model.calls) == 8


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
            "/chat", json={**thread, "message": "Hello! Update my phone to +1-202-555-0155"}
        ).json()
        assert result["response"] == "Hello!"
        assert result["interrupts"][0]["kind"] == "profile_update_confirmation"
        cancelled = client.post("/chat", json={**thread, "resume_payload": {"approved": False}})
        assert cancelled.json()["response"] == "The profile update was not applied."


def test_empty_chat_welcome_matches_greeting_reply() -> None:
    container = build_container()

    def entries(employee_id, day, end):
        assert employee_id == "E1001"
        assert day == end
        return [
            AttendanceEntry(
                employee_id=employee_id,
                attendance_date=day,
                check_in=datetime.combine(day, time(9)),
                check_out=datetime.combine(day, time(17, 30)),
            )
        ]

    with TestClient(
        create_app(replace(container, attendance_repo=Mock(get_entries=entries)))
    ) as client:
        welcome = client.get("/chat/welcome")
        assert welcome.status_code == 200
        assert welcome.json()["attendance"]["check_in"] == "09:00"
        assert welcome.json()["attendance"]["check_out"] == "17:30"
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


def test_chat_routes_absence_lookup_and_offers_only_absent_dates_for_regularization(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "hr_ai.application.features.attendance_status.graph.current_attendance_time",
        lambda _services: datetime(2025, 2, 11),
    )
    repository = Mock()
    missing = [date(2025, 1, 6), date(2025, 1, 9)]
    repository.get_absent_dates = Mock(return_value=missing)
    repository.submit_regularization = Mock()
    container = replace(build_container(), attendance_repo=repository)
    container.settings.adapters["llm_provider"] = "gemini"
    model = FakeLLM(
        {
            "router": (
                '{"operation":"attendance.absences","start_date":"2025-01-06","end_date":"2025-01-12"}'
            )
        }
    )
    container.llm = model
    with TestClient(create_app(container)) as client:
        thread = {"thread_id": "absence-to-regularization"}
        for message, start, end in (
            ("How many days was I absent last week?", date(2025, 2, 3), date(2025, 2, 9)),
            ("How many days was I absent last month?", date(2025, 1, 1), date(2025, 1, 31)),
            ("How many days was I absent in January 2025?", date(2025, 1, 1), date(2025, 1, 31)),
            (
                "How many days do I need to raise regularization for this month?",
                date(2025, 2, 1),
                date(2025, 2, 11),
            ),
        ):
            result = client.post("/chat", json={**thread, "message": message}).json()
            assert result["intent"] == "attendance_status"
            repository.get_absent_dates.assert_called_with("E1001", start, end)
        result = client.post(
            "/chat",
            json={**thread, "message": "How many days was I absent from 2025-01-06 to 2025-01-12?"},
        ).json()
        assert result["intent"] == "attendance_status"
        assert "marked **2**" in result["response"]
        assert "2025-01-06, 2025-01-09" in result["response"]
        assert len(model.calls) == 5
        model.scripted["router"] = '{"operation":"regularization.from_absences"}'
        result = client.post("/chat", json={**thread, "message": "Apply for regularization"}).json()
        assert "same check-in and check-out times" in result["response"]
        assert not result["interrupts"]
        result = client.post("/chat", json={**thread, "message": "Different times"}).json()
        assert result["interrupts"][0]["absent_dates"] == ["2025-01-06", "2025-01-09"]
    repository.get_absent_dates.assert_called_with("E1001", date(2025, 1, 6), date(2025, 1, 12))
    repository.submit_regularization.assert_not_called()


def test_chat_explains_regularization_cancellation_is_unavailable() -> None:
    with TestClient(create_app(build_container())) as client:
        for message in (
            "Cancel my regularisation request",
            "cancle my regularization requests",
            "How does regularization cancellation work?",
            "How do I withdraw my regularization request?",
        ):
            result = client.post(
                "/chat", json={"thread_id": "unsupported-regularization", "message": message}
            ).json()
            assert "isn't supported through this assistant" in result["response"]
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


def test_leave_chat_explains_zoho_rejection_after_confirmation() -> None:
    container = build_container()
    container.leave_repo.get_requests = Mock(side_effect=AssertionError("No local overlap check"))
    container.leave_repo.create_request = Mock(
        side_effect=IntegrationError(
            "Zoho declined the request", provider_code="INSUFFICIENT_BALANCE", status_code=400
        )
    )
    container.llm = FakeLLM({"answer": "Zoho reported INSUFFICIENT_BALANCE for this request."})
    day = date.today() + timedelta(days=1)
    thread = {"thread_id": "leave-zoho-rejection"}
    with TestClient(create_app(container)) as client:
        preview = client.post(
            "/chat", json={**thread, "message": f"Apply for annual leave on {day.isoformat()}"}
        ).json()
        confirmation = preview["interrupts"][0]
        assert confirmation["kind"] == "leave_request_confirmation"
        container.leave_repo.create_request.assert_not_called()
        response = client.post(
            "/chat",
            json={
                **thread,
                "resume_payload": {"approved": True, "expected_days": confirmation["days"]},
            },
        ).json()
        assert "Zoho reported INSUFFICIENT_BALANCE" in response["response"]
        assert not response["interrupts"]
        assert any(
            role == "answer" and "INSUFFICIENT_BALANCE" in prompt
            for role, prompt in container.llm.calls
        )
    container.leave_repo.create_request.assert_called_once()


def test_both_missing_punches_keeps_the_regularization_date() -> None:
    container = build_container()
    container.settings.adapters["llm_provider"] = "gemini"
    model = FakeLLM({"router": '{"operation":"regularization.apply","worked_date":"2026-11-10"}'})
    container.llm = model
    repository = Mock()
    repository.get_entries.return_value = []
    repository.submit_regularization = Mock()
    with TestClient(create_app(replace(container, attendance_repo=repository))) as client:
        thread = {"thread_id": "both-missing-punches"}
        first = client.post(
            "/chat", json={**thread, "message": "apply a regularization for 10 nov"}
        ).json()
        assert "or both?" in first["response"]
        model.scripted["router"] = '{"operation":"out_of_scope"}'
        for message, question in (
            ("both", "What was your actual check-in time on 2026-11-10?"),
            ("9 in the mornig", "What time did you check out?"),
        ):
            result = client.post("/chat", json={**thread, "message": message}).json()
            assert result["intent"] == "attendance_regularization"
            assert question in result["response"]
            assert not result["interrupts"]
        result = client.post("/chat", json={**thread, "message": "5 pm"}).json()
        preview = result["interrupts"][0]
        assert preview["kind"] == "regularization_preview_confirmation"
        assert preview["expected"]["check_in"] == "09:00:00"
        assert preview["expected"]["check_out"] == "17:00:00"
    assert len(model.calls) == 4
    repository.submit_regularization.assert_not_called()


def test_request_status_collects_id_then_service_in_separate_turns() -> None:
    container = build_container()
    container.leave_repo.get_request = Mock(
        return_value=LeaveRequest(
            employee_id="E1001",
            leave_type="annual",
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 1),
            requested_days=1,
            status="APPROVED",
        )
    )
    with TestClient(create_app(container)) as client:
        thread = {"thread_id": "clarify-request-reference"}
        for message, expected in (
            ("Check the approval for this request", "Share its type and request ID"),
            ("12345", "Is that a leave or regularization request?"),
            ("leave", "Leave request **12345** is currently **APPROVED**."),
        ):
            result = client.post("/chat", json={**thread, "message": message}).json()
            assert expected in result["response"]
            assert not result["interrupts"]
    container.leave_repo.get_request.assert_called_once_with("E1001", "12345")


def test_latest_leave_status_uses_request_date_and_handles_empty_history() -> None:
    container = build_container()
    container.settings.adapters["llm_provider"] = "gemini"
    model = FakeLLM({"router": '{"operation":"leave.history"}'})
    container.llm = model
    latest = LeaveRequest(
        employee_id="E1001",
        leave_type="annual",
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 1),
        requested_days=1,
        requested_on=date(2026, 11, 30),
        request_id="123",
        status="APPROVED",
    )
    older = latest.model_copy(
        update={"requested_on": date(2026, 11, 29), "request_id": "122", "status": "PENDING"}
    )
    container.leave_repo.get_requests = Mock(side_effect=[[latest, older], []])
    with TestClient(create_app(container)) as client:
        for thread, expected in (
            ("latest", "**123** is currently **APPROVED**"),
            ("empty", "no leave requests"),
        ):
            response = client.post(
                "/chat",
                json={"thread_id": thread, "message": "Did my last leave request get approved?"},
            )
            assert expected in response.json()["response"]
    assert [role for role, _prompt in model.calls] == ["router", "router"]


@pytest.mark.parametrize("leave_type", ["optional_holiday", "annual"])
def test_leave_preview_rejects_insufficient_balance(leave_type: str) -> None:
    container = build_container()
    day = date(2026, 12, 31)
    container.leave_repo.list_holidays = Mock(return_value=[Holiday(day, "Holiday", optional=True)])
    container.leave_repo.get_balance = Mock(
        return_value=LeaveBalance(employee_id="E1001", leave_type=leave_type, available_days=0.83)
    )
    with TestClient(create_app(container)) as client:
        response = client.post(
            "/leave/requests/preview",
            json={
                "leave_type": leave_type,
                "start_date": day.isoformat(),
                "end_date": day.isoformat(),
            },
        )
        assert response.status_code == 422
        assert "0.83 day(s) available" in response.json()["detail"]


@pytest.mark.parametrize("provide_checkout", [True, False])
def test_chat_regularization_preserves_provided_punch_times(provide_checkout: bool) -> None:
    repository = Mock()
    repository.get_entries.return_value = []
    repository.submit_regularization = Mock()
    thread = {"thread_id": "both-times-provided"}
    message = "Apply for regularization on 2025-01-06, missed both punches, check in at 9 am"
    if provide_checkout:
        message += " and check out at 6 pm"
    with TestClient(create_app(replace(build_container(), attendance_repo=repository))) as client:
        response = client.post("/chat", json={**thread, "message": message})
        if not provide_checkout:
            assert "What time did you check out?" in response.json()["response"]
            assert not response.json()["interrupts"]
            response = client.post("/chat", json={**thread, "message": "6 pm"})
        assert response.json()["interrupts"], response.json()
        preview = response.json()["interrupts"][0]
        assert preview["kind"] == "regularization_preview_confirmation"
        assert preview["expected"]["check_in"] == "09:00:00"
        assert preview["expected"]["check_out"] == "18:00:00"
        repository.submit_regularization.assert_not_called()


def test_missed_check_in_collects_missing_checkout_before_preview() -> None:
    container = build_container()
    container.settings.adapters["llm_provider"] = "gemini"
    container.llm = FakeLLM(
        {"router": '{"operation":"regularization.apply","worked_date":"2026-11-10"}'}
    )
    repository = Mock()
    repository.get_entries.return_value = []
    repository.submit_regularization = Mock()
    with TestClient(create_app(replace(container, attendance_repo=repository))) as client:
        thread = {"thread_id": "missing-checkout-follow-up"}
        for message, expected in (
            ("apply a regularization for 10 nov", "or both?"),
            ("check in", "actual check-in time"),
            ("9 am", "What time did you check out?"),
            ("5:30", "AM or PM?"),
        ):
            result = client.post("/chat", json={**thread, "message": message}).json()
            assert expected in result["response"]
            assert not result["interrupts"]
        result = client.post("/chat", json={**thread, "message": "PM"}).json()
        preview = result["interrupts"][0]
        assert preview["kind"] == "regularization_preview_confirmation"
        expected = preview["expected"]
        assert expected["check_in"] == "09:00:00"
        assert expected["check_out"] == "17:30:00"
        repository.submit_regularization.assert_not_called()
        repository.submit_regularization.return_value = RegularizationRequest(
            request_id="123",
            status="Pending",
            corrections={date(2026, 11, 10): (time(9), time(17, 30))},
        )
        confirmed = client.post(
            "/chat",
            json={
                **thread,
                "resume_payload": {"approved": True, "confirmed": True, "expected": expected},
            },
        )
        assert confirmed.status_code == 200
        assert "submitted and verified" in confirmed.json()["response"]
    repository.submit_regularization.assert_called_once()


def test_missed_checkout_preserves_time_when_checkin_is_also_missing() -> None:
    container = build_container()
    repository = Mock()
    repository.get_entries.return_value = []
    repository.submit_regularization = Mock()
    with TestClient(create_app(replace(container, attendance_repo=repository))) as client:
        thread = {"thread_id": "missing-checkin-follow-up"}
        for message in ("I forgot to check out", "2026-11-11"):
            client.post("/chat", json={**thread, "message": message})
        reply = client.post("/chat", json={**thread, "message": "5 pm"}).json()
        assert "**17:00**" in reply["response"]
        assert "What time did you check in?" in reply["response"]
        assert not reply["interrupts"]
        result = client.post("/chat", json={**thread, "message": "9 in the mornig"}).json()
        preview = result["interrupts"][0]
        assert preview["kind"] == "regularization_preview_confirmation"
        assert preview["expected"]["check_in"] == "09:00:00"
        assert preview["expected"]["check_out"] == "17:00:00"
        interrupted = client.post("/chat", json={**thread, "message": "yes"}).json()
        assert "choose Confirm or Cancel" in interrupted["response"]
        assert interrupted["interrupts"] == [preview]
        reset = client.post("/chat", json={**thread, "message": "no let start fresh"}).json()
        assert "deleted this conversation" in reset["response"]
        assert not reset["interrupts"]
        stale = client.post(
            "/chat",
            json={
                **thread,
                "resume_payload": {
                    "approved": True,
                    "confirmed": True,
                    "expected": preview["expected"],
                },
            },
        )
        assert stale.status_code == 409
    repository.submit_regularization.assert_not_called()


def test_new_regularization_does_not_reuse_draft_or_model_invented_times() -> None:
    container = build_container()
    container.settings.adapters["llm_provider"] = "gemini"
    model = FakeLLM({"router": '{"operation":"regularization.apply","worked_date":"2026-11-11"}'})
    container.llm = model
    repository = Mock()
    repository.get_entries.return_value = []
    repository.submit_regularization = Mock()
    with TestClient(create_app(replace(container, attendance_repo=repository))) as client:
        thread = {"thread_id": "regularization-new-draft"}
        for message in ("apply a regularization for 11 nov", "check out", "5 pm"):
            result = client.post("/chat", json={**thread, "message": message}).json()
        assert "What time did you check in?" in result["response"]
        model.scripted["router"] = (
            '{"operation":"regularization.apply","worked_date":"2026-11-11",'
            '"missing_time":"09:00","check_out_time":"17:00"}'
        )
        fresh = client.post(
            "/chat", json={**thread, "message": "pply a regularization for 11 nov"}
        ).json()
        assert "or both?" in fresh["response"]
        assert not fresh["interrupts"]
        assert '"recent_history": []' in model.calls[-1][1]
    repository.submit_regularization.assert_not_called()
