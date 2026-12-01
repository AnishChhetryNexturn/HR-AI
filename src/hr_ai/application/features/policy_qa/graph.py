import logging
from typing import Any

from langgraph.graph import END, START, StateGraph

from hr_ai.application.features.policy_qa.tools import retrieve_policy
from hr_ai.application.graph.state import GraphState
from hr_ai.application.guardrails.grounding_verifier import has_citations, verify_answer
from hr_ai.application.guardrails.refusal import refusal_response
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.policy import PolicyChunk

logger = logging.getLogger(__name__)


class PolicyQAState(GraphState, total=False):
    """Intermediate state for the explicit policy evidence pipeline."""

    retrieved_chunks: list[PolicyChunk]
    relevant_chunks: list[PolicyChunk]
    evidence: str
    sources: list[str]
    draft: str
    verification_passed: bool
    citation_valid: bool


def _is_short_follow_up(message: str) -> bool:
    words = message.split()
    return len(words) <= 4


def build_graph(services: RuntimeServices) -> Any:
    def retrieve(state: PolicyQAState) -> dict[str, list[PolicyChunk]]:
        query = state["message"]
        employee_id = state.get("employee_id")
        chunks = retrieve_policy(services, query, employee_id)
        if any(chunk.score >= services.retrieval_rules.minimum_score for chunk in chunks):
            return {"retrieved_chunks": chunks}

        if _is_short_follow_up(query):
            previous_user_message = next(
                (
                    item["content"]
                    for item in reversed(state.get("conversation", []))
                    if item.get("role") == "user"
                ),
                "",
            )
            if previous_user_message:
                contextual_query = f"{previous_user_message} {query}"
                return {
                    "retrieved_chunks": retrieve_policy(services, contextual_query, employee_id)
                }
        return {"retrieved_chunks": chunks}

    def relevance_gate(state: PolicyQAState) -> dict[str, list[PolicyChunk]]:
        relevant = [
            chunk
            for chunk in state.get("retrieved_chunks", [])
            if chunk.score >= services.retrieval_rules.minimum_score
        ]
        return {"relevant_chunks": relevant}

    def has_relevant_evidence(state: PolicyQAState) -> str:
        return "generate" if state.get("relevant_chunks") else "refuse"

    def generate(state: PolicyQAState) -> dict[str, Any]:
        chunks = state["relevant_chunks"]
        evidence = "\n".join(f"[{chunk.source}] {chunk.text}" for chunk in chunks)
        template = (services.config_dir / "prompts" / "policy_answer.md").read_text(
            encoding="utf-8"
        )
        draft = services.llm.generate(
            "answer",
            f"{template}\nQUESTION: {state['message']}\nPOLICY_EXCERPTS:\n{evidence}",
        )
        return {
            "draft": draft,
            "evidence": evidence,
            "sources": sorted({chunk.source for chunk in chunks}),
        }

    def verify(state: PolicyQAState) -> dict[str, bool]:
        return {
            "verification_passed": verify_answer(
                services, state.get("draft", ""), state.get("evidence", "")
            )
        }

    def check_citations(state: PolicyQAState) -> dict[str, bool]:
        return {"citation_valid": has_citations(state.get("draft", ""), state.get("sources", []))}

    def return_answer(state: PolicyQAState) -> dict[str, Any]:
        draft = state["draft"]
        citations = [source for source in state.get("sources", []) if f"[{source}]" in draft]
        return {"response": draft, "citations": citations}

    def refuse(state: PolicyQAState) -> dict[str, Any]:
        chunks = state.get("retrieved_chunks", [])
        if not state.get("relevant_chunks"):
            stage = "relevance"
        elif not state.get("verification_passed"):
            stage = "verification"
        elif not state.get("citation_valid"):
            stage = "citation"
        else:
            stage = "unknown"
        top_score = max((chunk.score for chunk in chunks), default=0.0)
        logger.warning(
            "Policy answer refused at %s stage (retrieved=%d, top_score=%.3f)",
            stage,
            len(chunks),
            top_score,
        )
        return {"response": refusal_response(services), "citations": []}

    graph = StateGraph(PolicyQAState)
    graph.add_node("retrieve", retrieve)
    graph.add_node("relevance_gate", relevance_gate)
    graph.add_node("generate", generate)
    graph.add_node("verify", verify)
    graph.add_node("citation_check", check_citations)
    graph.add_node("return_answer", return_answer)
    graph.add_node("refuse", refuse)
    graph.add_edge(START, "retrieve")
    graph.add_edge("retrieve", "relevance_gate")
    graph.add_conditional_edges(
        "relevance_gate",
        has_relevant_evidence,
        {"generate": "generate", "refuse": "refuse"},
    )
    graph.add_edge("generate", "verify")
    graph.add_edge("verify", "citation_check")
    graph.add_conditional_edges(
        "citation_check",
        lambda state: (
            "return_answer"
            if state.get("verification_passed") and state.get("citation_valid")
            else "refuse"
        ),
        {"return_answer": "return_answer", "refuse": "refuse"},
    )
    graph.add_edge("return_answer", END)
    graph.add_edge("refuse", END)
    return graph.compile()
