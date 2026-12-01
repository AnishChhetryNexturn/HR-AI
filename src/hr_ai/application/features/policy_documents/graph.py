import re
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from hr_ai.application.features.policy_documents.tools import build_policy_document_sync_service
from hr_ai.application.graph.state import GraphState
from hr_ai.application.runtime import RuntimeServices


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, Any]:
        sync_service = build_policy_document_sync_service(services)
        message = state["message"].strip()
        wants_sync = bool(re.search(r"\b(?:sync|refresh|update)\b", message, re.IGNORECASE))
        employee_id = state["employee_id"]
        documents = [
            document for document in sync_service.list_documents(employee_id) if document.importable
        ]
        if not wants_sync:
            if not documents:
                return {"response": "No policy documents are available to you."}
            available_names = ", ".join(document.name for document in documents)
            return {"response": f"Available policy documents: {available_names}"}

        if not documents:
            return {"response": "No policy documents are available to synchronize."}

        names = [document.name for document in documents]
        confirmation = interrupt(
            {
                "kind": "policy_sync_confirmation",
                "documents": names,
            }
        )
        approved = confirmation is True or (
            isinstance(confirmation, dict) and confirmation.get("approved") is True
        )
        if not approved:
            return {"response": "No policy documents were synchronized."}
        synchronized = sync_service.sync(employee_id)
        return {
            "response": (
                f"Synchronized {len(synchronized)} policy document(s): "
                + ", ".join(document.name for document in synchronized)
                if synchronized
                else "No policy documents were available to synchronize."
            )
        }

    graph = StateGraph(GraphState)
    graph.add_node("execute", execute)
    graph.add_edge(START, "execute")
    graph.add_edge("execute", END)
    return graph.compile()
