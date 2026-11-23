from pathlib import Path

from langgraph.types import Command

from hr_ai.application.graph.main_graph import build_main_graph
from hr_ai.container import build_container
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


def test_all_six_feature_plugins_run_with_mock_data() -> None:
    container = make_container()
    graph = build_main_graph(container)
    queries = (
        ("Hello", "welcome"),
        ("Am I eligible for 2 days of annual leave?", "leave_eligibility"),
        ("Show my leave balance", "leave_data"),
        ("Explain my loss of pay", "lop_analysis"),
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
