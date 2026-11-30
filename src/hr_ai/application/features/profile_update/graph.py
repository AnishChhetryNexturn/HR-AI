import re
from typing import Any

from langgraph.types import interrupt

from hr_ai.application.chat_text import without_acknowledgment
from hr_ai.application.features.profile_update.tools import (
    PROFILE_UPDATE,
    asks_about_editable_profile_fields,
    editable_profile_fields,
    match_profile_field,
    validate_profile_changes,
)
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.domain.errors import ValidationError


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        message = without_acknowledgment(state["message"]).strip()
        labels = editable_profile_fields(services)
        cleared = {"pending_action": "", "awaiting_detail": ""}
        pending = (
            state.get("awaiting_detail") if state.get("pending_action") == "profile_update" else ""
        )
        if pending and message.casefold().rstrip(".!?") in {"cancel", "never mind"}:
            return {**cleared, "response": "I cleared your profile update draft."}

        request = PROFILE_UPDATE.fullmatch(message)
        operation = state.get("structured_operation", {})
        value = None
        listing = asks_about_editable_profile_fields(message) or (
            operation.get("operation") == "profile.editable_fields"
        )
        if listing:
            field = None
        elif request:
            field = match_profile_field(request["field"], labels)
            value = request["value"]
        elif (field := match_profile_field(message, labels)) is not None:
            pass
        elif operation.get("operation") == "profile.update":
            field = operation.get("field")
            candidate = operation.get("value")
            if candidate and candidate in message:
                value = candidate
        elif pending in labels:
            field = pending
            value = message
            for prefix in ("to ", "as ", "is "):
                if value.casefold().startswith(prefix):
                    value = value[len(prefix) :]
                    break

        note = "Which fields you can edit depends on your profile and permissions."
        if field not in labels:
            options = ", ".join(f"**{label}**" for label in labels.values())
            denied = not listing and (
                bool(field)
                or bool(request and request["field"].casefold().strip(".?!") not in {
                    "profile", "profile details", "contact details", "personal details"
                })
            )
            guidance = (
                f"I can help update these profile fields in chat: {options}. {note}"
                if options
                else f"There are no profile fields configured for chat updates. {note}"
            )
            return {
                "response": (
                    "I don't have permission to update that profile field. " + guidance
                    if denied
                    else guidance
                ),
                "pending_action": "profile_update" if options else "",
                "awaiting_detail": "profile_field" if options else "",
            }

        waiting = {"pending_action": "profile_update", "awaiting_detail": field}
        if not value or not value.strip():
            return {**waiting, "response": f"What is your new **{labels[field]}**?"}
        if field == "phone" and not re.fullmatch(r"\+?[\d(). -]*\d[\d(). -]*", value.strip()):
            return {**waiting, "response": "Enter your new **phone number**, including its digits."}
        try:
            validated = validate_profile_changes(services, {field: value.strip()})
        except ValidationError:
            return {
                **waiting,
                "response": (
                    f"That value is invalid or too long. Enter your new **{labels[field]}**."
                ),
            }
        confirmation = interrupt({"kind": "profile_update_confirmation", "changes": validated})
        approved = confirmation is True or (
            isinstance(confirmation, dict) and confirmation.get("approved") is True
        )
        if not approved:
            return {**cleared, "response": "The profile update was not applied."}
        updated = services.employee_repo.update_profile(state["employee_id"], validated)
        services.auditor.record(
            AuditEvent(
                employee_id=state["employee_id"],
                action="profile_update",
                details={"fields": sorted(validated)},
            )
        )
        return {**cleared, "response": f"Profile updated for {updated.name}: {labels[field]}."}

    return build_feature_subgraph(execute)
