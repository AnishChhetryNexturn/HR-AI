import re
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from hr_ai.application.features.policy_documents.tools import build_policy_document_sync_service
from hr_ai.application.graph.state import GraphState
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.errors import IntegrationError


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, Any]:
        sync_service = build_policy_document_sync_service(services)
        message = state["message"].strip()
        operation = state.get("structured_operation", {}).get("operation")
        wants_sync = operation == "policy.files.import" or (
            not operation
            and bool(re.search(r"\b(?:import|sync|synchronize|refresh|update)\b", message, re.I))
        )
        employee_id = state["employee_id"]
        try:
            documents = sync_service.list_documents(employee_id)
        except (IntegrationError, RuntimeError, ValueError):
            return {
                "response": "I couldn't load your policy files. Try again or check Zoho People."
            }
        if not wants_sync:
            if not documents:
                return {"response": "No policy documents are available to you."}
            imported = services.employee_policy_store.imported_document_ids(employee_id)
            files = []
            for document in documents:
                status = "Ready to import" if document.importable else "Unsupported format"
                if document.document_id in imported:
                    status = "Imported"
                files.append(f"- {document.name} · {status}")
            return {
                "response": "**Available policy files**\n\n"
                + "\n".join(files)
                + "\n\nSay “import policy files” to choose files to import."
            }

        documents = [document for document in documents if document.importable]
        if not documents:
            return {"response": "There are no supported policy files available to import."}

        available_ids = {document.document_id for document in documents}
        confirmation = interrupt(
            {
                "kind": "policy_sync_confirmation",
                "documents": [document.name for document in documents],
                "files": [
                    {"id": document.document_id, "name": document.name} for document in documents
                ],
            }
        )
        approved = confirmation is True or (
            isinstance(confirmation, dict) and confirmation.get("approved") is True
        )
        if not approved:
            return {"response": "No policy documents were synchronized."}
        selected = confirmation.get("document_ids") if isinstance(confirmation, dict) else None
        if selected is None:
            selected = [document.document_id for document in documents]
        if (
            not isinstance(selected, list)
            or not selected
            or any(not isinstance(item, str) or item not in available_ids for item in selected)
        ):
            return {"response": "Choose at least one available policy file and try again."}
        try:
            synchronized = sync_service.sync(employee_id, selected)
        except ValueError as exc:
            return {"response": str(exc)}
        except (IntegrationError, RuntimeError):
            return {
                "response": "I couldn't import the selected files. Try again or check Zoho People."
            }
        skipped = len(selected) - len(synchronized)
        summary = f"Imported {len(synchronized)} policy file(s).\n\n"
        summary += "\n".join(f"- {document.name}" for document in synchronized)
        if skipped:
            summary += f"\n\nNo readable text was found in {skipped} selected file(s)."
        return {
            "response": summary,
        }

    graph = StateGraph(GraphState)
    graph.add_node("execute", execute)
    graph.add_edge(START, "execute")
    graph.add_edge("execute", END)
    return graph.compile()
