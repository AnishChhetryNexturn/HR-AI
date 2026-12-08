import re
from typing import Any

from langgraph.graph import END, START, StateGraph

from hr_ai.application.features.policy_qa.tools import (
    asks_for_certification_catalog,
    retrieve_policy,
    select_certification_catalog,
)
from hr_ai.application.graph.state import GraphState
from hr_ai.application.guardrails.grounding_verifier import has_citations, verify_answer
from hr_ai.application.guardrails.refusal import refusal_response
from hr_ai.application.policy_documents import PolicyDocumentSyncService
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.entities.policy_document import PolicyDocument
from hr_ai.domain.errors import IntegrationError

_GENERIC_FILE_TERMS = {
    "company",
    "document",
    "employee",
    "employees",
    "file",
    "global",
    "group",
    "guide",
    "hr",
    "india",
    "leave",
    "nexturn",
    "policies",
    "policy",
    "pdf",
    "docx",
}


def _matching_documents(question: str, documents: list[PolicyDocument]) -> list[PolicyDocument]:
    question_terms = set(re.findall(r"[^\W_]+", question.casefold()))
    terms = question_terms - _GENERIC_FILE_TERMS
    titles = [
        (document, set(re.findall(r"[^\W_]+", document.name.rsplit(".", 1)[0].casefold())))
        for document in documents
    ]
    specific = [document for document, title in titles if terms & title]
    if specific or "leave" not in question_terms:
        return specific
    return [document for document, title in titles if {"leave", "policy"} <= title]


def _unavailable_policy_reason(
    services: RuntimeServices,
    employee_id: str,
    question: str,
    documents: list[PolicyDocument] | None,
) -> str:
    if documents is None:
        return (
            "I couldn't check which policy files you can access in Zoho People. Try again shortly."
        )
    imported = services.employee_policy_store.imported_document_ids(employee_id)
    matches = _matching_documents(question, documents)
    ready = [
        document.name
        for document in matches
        if document.importable and document.document_id not in imported
    ]
    if ready:
        return (
            "These available files may cover your question and haven't been imported yet.\n\n"
            + "\n".join(f"- {name}" for name in ready)
            + "\n\nSay “import policy files” to choose them, then ask your question again."
        )
    if any(document.document_id in imported for document in matches):
        return "I couldn't find enough information to answer in the imported policy files."
    if matches:
        return (
            "I found files that may cover your question, but their formats can't be imported.\n\n"
            + "\n".join(f"- {document.name}" for document in matches)
        )
    return (
        "I couldn't find an answer in the imported policies or a matching filename "
        "in the files available to you. Say “list policy files” to browse them."
    )


class PolicyQAState(GraphState, total=False):
    """Intermediate state for the explicit policy evidence pipeline."""

    retrieved_chunks: list[PolicyChunk]
    relevant_chunks: list[PolicyChunk]
    evidence: str
    sources: list[str]
    draft: str
    verification_passed: bool
    citation_valid: bool
    retried_answer: bool
    deterministic_catalog_answer: bool
    policy_catalog: list[PolicyDocument] | None
    certification_catalog: PolicyDocument | None


def _is_short_follow_up(message: str) -> bool:
    words = message.split()
    return len(words) <= 4


def _certification_catalog_answer(chunks: list[PolicyChunk]) -> str:
    entries: list[tuple[str, str, list[str]]] = []
    seen: set[tuple[str, str]] = set()
    ordered_chunks = sorted(
        chunks,
        key=lambda chunk: (
            chunk.source,
            int(chunk.chunk_id.rsplit("-", 1)[-1])
            if chunk.chunk_id.rsplit("-", 1)[-1].isdigit()
            else 0,
        ),
    )
    for chunk in ordered_chunks:
        row = re.sub(r"^Worksheet .+?, row \d+:\s*", "", chunk.text, count=1)
        legacy_headers: list[str] | None = None
        legacy_header_match = re.search(r"\s*First populated row:\s*(.+)$", row)
        if legacy_header_match:
            legacy_headers = [
                value.strip()
                for value in re.split(r"\s*[|·]\s*", legacy_header_match.group(1))
                if value.strip()
            ]
            row = row[: legacy_header_match.start()].strip()

        row_cells = [_clean_catalog_cell(value) for value in re.split(r"\s*[|·]\s*", row)]
        labeled_fields = [field.partition(":") for field in row_cells]
        if legacy_headers and len(legacy_headers) == len(row_cells):
            labeled_fields = [
                (header, ":", value)
                for header, value in zip(legacy_headers, row_cells, strict=True)
            ]

        primary_index = next(
            (
                index
                for index, (label, separator, value) in enumerate(labeled_fields)
                if separator
                and re.search(r"certification|course|title", label, re.IGNORECASE)
                and value.strip()
            ),
            None,
        )
        if primary_index is None:
            title_index = next(
                (
                    index
                    for index, value in enumerate(row_cells)
                    if re.search(r"\bAWS Certified\b", value, re.IGNORECASE)
                ),
                None,
            )
            if title_index is not None:
                labeled_fields = [
                    (
                        legacy_headers[index]
                        if legacy_headers and index < len(legacy_headers)
                        else "",
                        ":" if legacy_headers else "",
                        value,
                    )
                    for index, value in enumerate(row_cells)
                ]
                primary_index = title_index

        if primary_index is None:
            entry = " · ".join(value for value in row_cells if value)
            details: list[str] = []
        else:
            title = labeled_fields[primary_index][2].strip()
            fields = [
                (" ".join(label.split()), _clean_catalog_cell(value))
                for index, (label, separator, value) in enumerate(labeled_fields)
                if index != primary_index and separator and value.strip()
            ]
            identity = [
                (label, value)
                for label, value in fields
                if re.search(r"category|skill|role|vertical", label, re.IGNORECASE)
            ]
            experience = [
                (label, value)
                for label, value in fields
                if re.search(r"0\s*[-–]\s*5|5\s*[-–]\s*10|10\s*\+", label)
            ]
            costs = [
                (label, value)
                for label, value in fields
                if re.search(r"cost|duration", label, re.IGNORECASE)
            ]
            grouped = identity + experience + costs
            other = [(label, value) for label, value in fields if (label, value) not in grouped]
            details = []
            if identity:
                details.append(_format_catalog_fields(identity))
            if experience:
                details.append(
                    "**Experience levels:** "
                    + " · ".join(f"{label}: {value}" for label, value in experience)
                )
            if costs:
                details.append(_format_catalog_fields(costs))
            for label, value in other:
                display_label = _catalog_display_label(label)
                if re.search(r"link|url", label, re.IGNORECASE):
                    details.append(f"**More information:** {value}")
                else:
                    details.append(f"**{display_label}:** {value}")
            entry = f"### {title}"
        key = (chunk.source, " ".join(value for value in row_cells if value).casefold())
        if entry and key not in seen:
            seen.add(key)
            entries.append((entry, chunk.source, details))

    if not entries:
        return "I couldn't extract certification entries from the imported workbook."
    sections = []
    for source in sorted({source for _, source, _ in entries}):
        records = [
            "\n".join([title, *details])
            for title, entry_source, details in entries
            if entry_source == source
        ]
        sections.append(f"## From [{source}]\n\n" + "\n\n---\n\n".join(records))
    return "Matching certification entries:\n\n" + "\n\n".join(sections)


def _format_catalog_fields(fields: list[tuple[str, str]]) -> str:
    return " · ".join(f"**{_catalog_display_label(label)}:** {value}" for label, value in fields)


def _catalog_display_label(label: str) -> str:
    label = re.sub(r"\s*/\s*", " / ", " ".join(label.split()))
    return label.strip(" :")


def _clean_catalog_cell(value: str) -> str:
    value = re.sub(r"\*\*(.*?)\*\*", r"\1", value.strip())
    value = re.sub(r"https:\s*/\s*/", "https://", value, flags=re.IGNORECASE)
    value = re.sub(r"http:\s*/\s*/", "http://", value, flags=re.IGNORECASE)
    return " ".join(value.split())


def build_graph(services: RuntimeServices) -> Any:
    def retrieve(state: PolicyQAState) -> dict[str, Any]:
        query = state["message"]
        employee_id = state.get("employee_id")
        if not employee_id:
            return {"retrieved_chunks": [], "policy_catalog": None}
        try:
            documents = PolicyDocumentSyncService(services).list_documents(employee_id)
        except (IntegrationError, RuntimeError, ValueError):
            return {"retrieved_chunks": [], "policy_catalog": None}
        if asks_for_certification_catalog(query):
            catalog = select_certification_catalog(services, employee_id, documents)
            chunks = []
            requested_acronyms: set[str] = set()
            if catalog is not None:
                chunks = retrieve_policy(services, query, employee_id, [catalog], all_matches=True)
                if not any(
                    chunk.score >= services.retrieval_rules.minimum_score for chunk in chunks
                ):
                    chunks = retrieve_policy(
                        services, "worksheet", employee_id, [catalog], all_matches=True
                    )
                requested_acronyms = {
                    token.casefold() for token in re.findall(r"\b[A-Z0-9]{2,}\b", query)
                }
                if requested_acronyms:
                    chunks = [
                        chunk
                        for chunk in chunks
                        if requested_acronyms.issubset(
                            {token.casefold() for token in re.findall(r"\b\w+\b", chunk.text)}
                        )
                    ]
                chunks = [chunk.model_copy(update={"source": catalog.name}) for chunk in chunks]
            return {
                "retrieved_chunks": chunks,
                "policy_catalog": documents,
                "certification_catalog": catalog,
                "deterministic_catalog_answer": bool(requested_acronyms)
                if catalog is not None
                else False,
            }
        matching = _matching_documents(query, documents)
        chunks = retrieve_policy(services, query, employee_id, matching or documents)
        if matching or any(
            chunk.score >= services.retrieval_rules.minimum_score for chunk in chunks
        ):
            return {"retrieved_chunks": chunks, "policy_catalog": documents}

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
                    "retrieved_chunks": retrieve_policy(
                        services,
                        contextual_query,
                        employee_id,
                        _matching_documents(contextual_query, documents) or documents,
                    ),
                    "policy_catalog": documents,
                }
        return {"retrieved_chunks": chunks, "policy_catalog": documents}

    def relevance_gate(state: PolicyQAState) -> dict[str, list[PolicyChunk]]:
        if state.get("certification_catalog") is not None:
            return {"relevant_chunks": state.get("retrieved_chunks", [])}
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
        sources = sorted({chunk.source for chunk in chunks})
        if state.get("deterministic_catalog_answer"):
            return {
                "draft": _certification_catalog_answer(chunks),
                "evidence": evidence,
                "sources": sources,
                "deterministic_catalog_answer": True,
            }
        template = (services.config_dir / "prompts" / "policy_answer.md").read_text(
            encoding="utf-8"
        )
        retry_instruction = (
            "\nThe previous draft failed verification. Give a shorter answer using only "
            "explicit statements from the excerpts, with exact filename citations."
            if state.get("retried_answer")
            else ""
        )
        draft = services.llm.generate(
            "answer",
            f"{template}{retry_instruction}\nQUESTION: {state['message']}\n"
            f"POLICY_EXCERPTS:\n{evidence}",
        )
        return {
            "draft": draft,
            "evidence": evidence,
            "sources": sources,
        }

    def verify(state: PolicyQAState) -> dict[str, bool]:
        if state.get("deterministic_catalog_answer"):
            return {"verification_passed": True}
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
        employee_id = state.get("employee_id")
        if (
            asks_for_certification_catalog(state["message"])
            and state.get("policy_catalog") is not None
        ):
            catalog = state.get("certification_catalog")
            if catalog is None:
                return {
                    "response": "I couldn't find a certification catalog workbook in Zoho People.",
                    "citations": [],
                }
            if (
                catalog.importable
                and employee_id
                and catalog.document_id
                not in (services.employee_policy_store.imported_document_ids(employee_id))
            ):
                return {
                    "response": f"**{catalog.name}** is available in Zoho People and hasn't been "
                    "imported yet. Say “import policy files” to select it.",
                    "citations": [],
                }
            return {
                "response": f"I couldn't find enough information in **{catalog.name}**.",
                "citations": [],
            }
        response = (
            _unavailable_policy_reason(
                services, employee_id, state["message"], state.get("policy_catalog")
            )
            if not state.get("relevant_chunks") and employee_id
            else refusal_response(services)
        )
        return {"response": response, "citations": []}

    graph = StateGraph(PolicyQAState)
    graph.add_node("retrieve", retrieve)
    graph.add_node("relevance_gate", relevance_gate)
    graph.add_node("generate", generate)
    graph.add_node("verify", verify)
    graph.add_node("citation_check", check_citations)
    graph.add_node("return_answer", return_answer)
    graph.add_node("refuse", refuse)
    graph.add_node("retry_answer", lambda _: {"retried_answer": True})
    graph.add_edge("retry_answer", "generate")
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
            if state.get("retried_answer")
            else "retry_answer"
        ),
        {"return_answer": "return_answer", "retry_answer": "retry_answer", "refuse": "refuse"},
    )
    graph.add_edge("return_answer", END)
    graph.add_edge("refuse", END)
    return graph.compile()
