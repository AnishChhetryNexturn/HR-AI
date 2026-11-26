from datetime import date, timedelta
from pathlib import Path

from langgraph.types import Command

from hr_ai.application.features.attendance_action.tools import current_attendance_time
from hr_ai.application.features.leave_request.tools import parse_leave_draft
from hr_ai.application.graph.main_graph import build_main_graph
from hr_ai.container import build_container
from hr_ai.domain.entities.attendance import AttendanceLocation
from hr_ai.domain.entities.leave import LeaveRequest
from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.infrastructure.llm.fake_llm import FakeLLM
from hr_ai.settings import Settings

ROOT = Path(__file__).parents[2]


def make_container(script: dict[str, str] | None = None):
    settings = Settings.from_yaml(ROOT / "config" / "app.yaml")
    container = build_container(settings)
    container.llm = FakeLLM(script)
    return container


def test_routes_policy_question_with_citation() -> None:
    container = make_container()
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "policy-test"}},
    )
    assert result["intent"] == "policy_qa"
    assert "ml_pl.md" in result["response"]


def test_out_of_scope_request_is_refused() -> None:
    container = make_container()
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "Tell me a joke about space."},
        {"configurable": {"thread_id": "refusal-test"}},
    )
    assert result["intent"] == "out_of_scope"
    assert "supported HR topics" in result["response"]


def test_unknown_router_result_is_routed_to_out_of_scope() -> None:
    container = make_container({"router": "unregistered_feature"})
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "unknown-intent-test"}},
    )
    assert result["intent"] == "out_of_scope"
    assert "supported HR topics" in result["response"]


def test_profile_update_requires_confirmation_before_write() -> None:
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "profile-test"}}
    graph.invoke(
        {"employee_id": "E1001", "message": "update phone to +1-555-0111"},
        config,
    )
    snapshot = graph.get_state(config)
    assert snapshot.tasks[0].interrupts
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-555-0101"
    completed = graph.invoke(Command(resume=True), config)
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-555-0111"
    assert completed["response"]
    assert len(container.auditor.events) == 1


def test_low_confidence_policy_refuses_without_answer_or_verifier_call() -> None:
    container = make_container()
    container.policy_retriever.retrieve = lambda query, limit: [
        PolicyChunk(chunk_id="weak", text="irrelevant", source="unrelated.md", score=0.01)
    ]
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "low-confidence-test"}},
    )
    assert result["intent"] == "policy_qa"
    assert [role for role, _ in container.llm.calls] == ["router"]


def test_policy_answer_without_exact_citation_is_refused() -> None:
    container = make_container(
        {"answer": "The policy provides leave. See ml_pl.md.", "verifier": "supported"}
    )
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "missing-citation-test"}},
    )
    assert result["citations"] == []
    assert "supported HR topics" in result["response"]
    assert [role for role, _ in container.llm.calls] == ["router", "answer", "verifier"]


def test_policy_answer_rejected_by_verifier_is_refused() -> None:
    container = make_container(
        {"answer": "The policy provides leave. [ml_pl.md]", "verifier": "unsupported"}
    )
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "unsupported-answer-test"}},
    )
    assert result["citations"] == []
    assert "supported HR topics" in result["response"]


def test_policy_follow_up_uses_conversation_context() -> None:
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "policy-follow-up-test"}}
    graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        config,
    )
    follow_up = graph.invoke({"message": "Tell me more."}, config)
    assert follow_up["intent"] == "policy_qa"
    assert follow_up["citations"]


def test_policy_answer_with_unrecognized_verdict_is_refused() -> None:
    container = make_container(
        {"answer": "The policy provides leave. [ml_pl.md]", "verifier": "probably"}
    )
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "What is the medical leave policy?"},
        {"configurable": {"thread_id": "invalid-verdict-test"}},
    )
    assert result["citations"] == []
    assert "supported HR topics" in result["response"]


def test_core_feature_plugins_run_with_mock_data() -> None:
    container = make_container()
    graph = build_main_graph(container)
    queries = (
        ("Hello", "welcome"),
        ("Am I eligible for 2 days of annual leave?", "leave_eligibility"),
        ("Show my leave balance", "leave_data"),
        ("Update phone to +1-555-0199", "profile_update"),
        ("What is the medical leave policy?", "policy_qa"),
    )
    for index, (message, expected_intent) in enumerate(queries):
        config = {"configurable": {"thread_id": f"feature-{index}"}}
        result = graph.invoke(
            {"employee_id": "E1001", "message": message},
            config,
        )
        if expected_intent == "profile_update":
            snapshot = graph.get_state(config)
            assert snapshot.tasks[0].interrupts
            result = graph.invoke(Command(resume=True), config)
        assert result["intent"] == expected_intent
        assert result["response"].strip()


def test_leave_data_response_is_readable_and_does_not_expose_json() -> None:
    container = make_container()
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "Show my leave balance"},
        {"configurable": {"thread_id": "readable-leave-balance"}},
    )

    response = result["response"]
    assert result["intent"] == "leave_data"
    assert "Your leave balances:" in response
    assert "Bereavement: 0 days available (0 days used)" in response
    assert "Personal: 5 days available (1 day used)" in response
    assert "Annual: 12 days available (6 days used)" in response
    assert "Compensatory Off: 0 days available (0 days used)" in response
    assert "Optional Holiday: 0 days available (0 days used)" in response
    assert "Annual: 2 days requested, Dec 10, 2026 to Dec 11, 2026" in response
    assert '"balances"' not in response


def test_direct_profile_update_example_routes_without_llm() -> None:
    container = make_container()
    graph = build_main_graph(container)
    result = graph.invoke(
        {"employee_id": "E1001", "message": "update my phone number"},
        {"configurable": {"thread_id": "direct-profile-update"}},
    )

    assert result["intent"] == "profile_update"
    assert result["response"] == "Please specify an editable profile field and its new value."
    assert not result.get("interrupts")
    assert container.llm.calls == []


def test_phone_update_phrase_pauses_for_confirmation_before_writing() -> None:
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "direct-phone-update"}}
    graph.invoke(
        {"employee_id": "E1001", "message": "update phone to +1-555-0188"},
        config,
    )

    snapshot = graph.get_state(config)
    assert snapshot.values["intent"] == "profile_update"
    assert snapshot.tasks[0].interrupts[0].value["changes"] == {"phone": "+1-555-0188"}
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-555-0101"
    assert container.llm.calls == []


def test_welcome_lists_available_actions_without_script_placeholders() -> None:
    container = make_container()
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": "What can you help me with?"},
        {"configurable": {"thread_id": "welcome-capabilities"}},
    )

    assert result["intent"] == "welcome"
    assert "request leave for one or more days" in result["response"]
    assert "cancel eligible future requests" in result["response"]
    assert "check-in or check-out" in result["response"]
    assert "[Employee Name]" not in result["response"]


def test_common_greetings_get_welcome_and_capabilities_without_llm_routing() -> None:
    container = make_container()
    graph = build_main_graph(container)

    for index, message in enumerate(("hi", "hey", "good morning", "how are you?")):
        result = graph.invoke(
            {"employee_id": "E1001", "message": message},
            {"configurable": {"thread_id": f"greeting-{index}"}},
        )

        assert result["intent"] == "welcome"
        assert "I'm your HR assistant" in result["response"]
        assert "answer HR policy questions" in result["response"]
        assert "What would you like help with?" in result["response"]

    assert container.llm.calls == []


def test_leave_eligibility_response_uses_plain_language() -> None:
    container = make_container()
    result = build_main_graph(container).invoke(
        {"employee_id": "E1001", "message": "Am I eligible for 2 days of annual leave?"},
        {"configurable": {"thread_id": "plain-leave-eligibility"}},
    )

    assert result["intent"] == "leave_eligibility"
    assert "enough Earned Leave for 2 day(s)" in result["response"]
    assert not result["response"].startswith("{")


def test_chat_leave_parser_handles_abbreviated_month_ranges() -> None:
    container = make_container()
    draft = parse_leave_draft("Apply for annual leave Nov 26-27, 2026", container)

    assert draft.clarification is None
    assert [day.leave_date for day in draft.days] == [date(2026, 11, 26), date(2026, 11, 27)]

    separate_dates = parse_leave_draft(
        "Annual leave on 2026-12-14 and 2026-12-16",
        container,
    )
    assert separate_dates.clarification is None
    assert [day.leave_date for day in separate_dates.days] == [
        date(2026, 12, 14),
        date(2026, 12, 16),
    ]

    for message in (
        "Annual leave Dec 14th-16th, 2026",
        "Annual leave 14th to 16th December 2026",
    ):
        ordinal_range = parse_leave_draft(message, container)
        assert ordinal_range.clarification is None
        assert [day.leave_date for day in ordinal_range.days] == [
            date(2026, 12, 14),
            date(2026, 12, 15),
            date(2026, 12, 16),
        ]


def test_chat_leave_request_accepts_ordinal_date_follow_up(monkeypatch) -> None:
    monkeypatch.setattr(
        "hr_ai.application.features.leave_request.tools._organization_today",
        lambda _services: date(2026, 11, 26),
    )
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "ordinal-date-follow-up"}}
    initial = graph.invoke(
        {"employee_id": "E1001", "message": "Apply for annual leave"},
        config,
    )
    assert "What date or date range" in initial["response"]
    router_call_count = sum(role == "router" for role, _prompt in container.llm.calls)

    result = graph.invoke({"message": "4th december"}, config)
    snapshot = graph.get_state(config)

    assert result["intent"] == "leave_request"
    assert snapshot.tasks[0].interrupts[0].value["start_date"] == "2026-12-04"
    assert snapshot.tasks[0].interrupts[0].value["end_date"] == "2026-12-04"
    assert sum(role == "router" for role, _prompt in container.llm.calls) == router_call_count


def test_chat_leave_request_collects_details_and_requires_confirmation() -> None:
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "chat-leave-request"}}
    start = date.today() + timedelta(days=7)
    while start.weekday() >= 5:
        start += timedelta(days=1)

    first = graph.invoke(
        {"employee_id": "E1001", "message": "Apply my leave"},
        config,
    )
    assert "leave type and date" in first["response"]
    assert len(container.leave_repo.get_requests("E1001")) == 1

    second = graph.invoke({"message": f"Annual leave on {start.isoformat()} half day"}, config)
    assert "first-half" in second["response"]

    graph.invoke({"message": "first half"}, config)
    snapshot = graph.get_state(config)
    confirmation = snapshot.tasks[0].interrupts[0].value
    assert confirmation["kind"] == "leave_request_confirmation"
    assert confirmation["requested_days"] == 0.5
    assert len(container.leave_repo.get_requests("E1001")) == 1

    completed = graph.invoke(
        Command(resume={"approved": True, "expected_days": confirmation["days"]}),
        config,
    )
    assert "submitted for approval" in completed["response"]
    assert len(container.leave_repo.get_requests("E1001")) == 2
    assert container.auditor.events[-1].action == "leave_request_submitted"


def test_chat_leave_request_accepts_a_date_range_for_multiple_days(monkeypatch) -> None:
    today = date(2026, 11, 26)
    monkeypatch.setattr(
        "hr_ai.application.features.leave_request.tools._organization_today",
        lambda _services: today,
    )
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "multi-day-leave-request"}}

    graph.invoke(
        {"employee_id": "E1001", "message": "Apply for annual leave from 2026-12-14 to 2026-12-16"},
        config,
    )

    snapshot = graph.get_state(config)
    confirmation = snapshot.tasks[0].interrupts[0].value
    assert confirmation["requested_days"] == 3
    assert [day["leave_date"] for day in confirmation["days"]] == [
        "2026-12-14",
        "2026-12-15",
        "2026-12-16",
    ]
    submitted = graph.invoke(
        Command(resume={"approved": True, "expected_days": confirmation["days"]}),
        config,
    )
    assert "3 day(s)" in submitted["response"]
    assert container.leave_repo.get_requests("E1001")[-1].requested_days == 3


def test_chat_leave_cancellation_requires_confirmation_and_updates_status(monkeypatch) -> None:
    monkeypatch.setattr(
        "hr_ai.application.features.leave_request.tools._organization_today",
        lambda _services: date(2026, 11, 26),
    )
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "cancel-leave-request"}}

    graph.invoke({"employee_id": "E1001", "message": "Cancel my leave"}, config)
    snapshot = graph.get_state(config)
    confirmation = snapshot.tasks[0].interrupts[0].value
    assert confirmation == {
        "kind": "leave_cancel_confirmation",
        "request_id": "mock-1",
        "leave_type": "Earned Leave",
        "start_date": "2026-12-10",
        "end_date": "2026-12-11",
        "requested_days": 2,
        "status": "PENDING",
    }
    assert container.leave_repo.get_request("E1001", "mock-1").status == "PENDING"

    completed = graph.invoke(Command(resume={"approved": True}), config)

    assert "was cancelled" in completed["response"]
    assert container.leave_repo.get_request("E1001", "mock-1").status == "CANCELLED"
    assert container.auditor.events[-1].action == "leave_request_cancelled"


def test_chat_leave_cancellation_selects_by_reference_when_requests_are_ambiguous(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "hr_ai.application.features.leave_request.tools._organization_today",
        lambda _services: date(2026, 11, 26),
    )
    container = make_container()
    container.leave_repo.create_request(
        LeaveRequest(
            employee_id="E1001",
            leave_type="annual",
            start_date=date(2026, 12, 21),
            end_date=date(2026, 12, 21),
            requested_days=1,
        )
    )
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "select-leave-to-cancel"}}

    first = graph.invoke(
        {"employee_id": "E1001", "message": "Cancel my leave"},
        config,
    )
    assert "Reference mock-1" in first["response"]
    assert "Reference mock-2" in first["response"]
    assert graph.get_state(config).values["pending_action"] == "leave_cancel"

    graph.invoke({"message": "mock-2"}, config)
    confirmation = graph.get_state(config).tasks[0].interrupts[0].value
    assert confirmation["request_id"] == "mock-2"


def test_chat_attendance_punches_require_confirmation_and_location() -> None:
    container = make_container()
    graph = build_main_graph(container)
    config = {"configurable": {"thread_id": "chat-attendance"}}

    graph.invoke({"employee_id": "E1001", "message": "Check me in"}, config)
    snapshot = graph.get_state(config)
    confirmation = snapshot.tasks[0].interrupts[0].value
    assert confirmation == {"kind": "attendance_confirmation", "punch_type": "check_in"}
    punch_date = current_attendance_time(container).date()
    assert container.attendance_repo.get_entries("E1001", punch_date, punch_date) == []

    location = AttendanceLocation(latitude=37.7749, longitude=-122.4194, accuracy=10)
    checked_in = graph.invoke(
        Command(resume={"approved": True, "location": location.model_dump()}),
        config,
    )
    assert "checked in" in checked_in["response"]
    assert "recorded and verified" in checked_in["response"]

    graph.invoke({"message": "Check me out"}, config)
    snapshot = graph.get_state(config)
    confirmation = snapshot.tasks[0].interrupts[0].value
    assert confirmation["punch_type"] == "check_out"
    checked_out = graph.invoke(
        Command(resume={"approved": True, "location": location.model_dump()}),
        config,
    )
    assert "checked out" in checked_out["response"]
    assert container.auditor.events[-1].action == "attendance_check_out"
