from pathlib import Path

import yaml
from langgraph.types import Command

from hr_ai.application.graph.main_graph import build_main_graph
from hr_ai.container import build_container
from hr_ai.infrastructure.llm.fake_llm import FakeLLM

ROOT = Path(__file__).parents[2]


def test_golden_evaluation_cases(zoho_policy_catalog) -> None:
    cases = yaml.safe_load((Path(__file__).parent / "golden_questions.yaml").read_text())
    container = zoho_policy_catalog(build_container(), imported=True)
    container.llm = FakeLLM()
    graph = build_main_graph(container)
    for index, case in enumerate(cases):
        config = {"configurable": {"thread_id": f"eval-{index}"}}
        result = graph.invoke(
            {"employee_id": "E1001", "message": case["question"]},
            config,
        )
        assert result["intent"] == case["expected_intent"]
        if case["expected_behavior"] == "refuse":
            assert "supported HR topics" in result["response"]
        elif case["expected_behavior"] == "confirmation":
            snapshot = graph.get_state(config)
            assert snapshot.tasks[0].interrupts
            result = graph.invoke(Command(resume=True), config)
            assert result["response"]
        elif case["expected_behavior"] == "cited_answer":
            assert result["citations"]
        else:
            assert result["response"].strip()
