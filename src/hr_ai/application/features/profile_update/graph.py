from typing import Any

from langgraph.types import interrupt

from hr_ai.application.features.profile_update.tools import validate_profile_changes
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.audit import AuditEvent


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        message = state["message"].lower()
        changes: dict[str, str] = {}
        for field in services.field_policy.editable_fields:
            if field in message:
                for separator in (" to ", " as ", " is "):
                    if separator in message:
                        changes[field] = message.split(separator, 1)[1].strip()
                        break
        if not changes:
            return {"response": "Please specify an editable profile field and its new value."}
        validated = validate_profile_changes(services, changes)
        confirmation = interrupt({"kind": "profile_update_confirmation", "changes": validated})
        approved = confirmation is True or (
            isinstance(confirmation, dict) and confirmation.get("approved") is True
        )
        if not approved:
            return {"response": "The profile update was not applied."}
        updated = services.employee_repo.update_profile(state["employee_id"], validated)
        services.auditor.record(
            AuditEvent(
                employee_id=state["employee_id"],
                action="profile_update",
                details={"fields": sorted(validated)},
            )
        )
        return {"response": f"Profile updated for {updated.name}: {', '.join(sorted(validated))}."}

    return build_feature_subgraph(execute)
