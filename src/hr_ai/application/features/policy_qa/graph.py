from typing import Any

from hr_ai.application.features.policy_qa.tools import retrieve_policy
from hr_ai.application.graph.state import GraphState
from hr_ai.application.guardrails.grounding_verifier import has_citations, verify_answer
from hr_ai.application.guardrails.refusal import refusal_response
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, Any]:
        chunks = retrieve_policy(services, state["message"])
        relevant_chunks = [
            chunk for chunk in chunks if chunk.score >= services.retrieval_rules.minimum_score
        ]
        if not relevant_chunks:
            return {"response": refusal_response(services), "citations": []}

        evidence = "\n".join(f"[{chunk.source}] {chunk.text}" for chunk in relevant_chunks)
        answer_template = (services.config_dir / "prompts" / "policy_answer.md").read_text(
            encoding="utf-8"
        )
        draft = services.llm.generate(
            "answer",
            f"{answer_template}\nQUESTION: {state['message']}\nPOLICY_EXCERPTS:\n{evidence}",
        )
        sources = {chunk.source for chunk in relevant_chunks}
        if not has_citations(draft, sources):
            return {"response": refusal_response(services), "citations": []}
        if not verify_answer(services, draft, evidence):
            return {"response": refusal_response(services), "citations": []}
        return {"response": draft, "citations": sorted(sources)}

    return build_feature_subgraph(execute)
