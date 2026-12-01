import logging
from typing import Any

from langgraph.types import interrupt

from hr_ai.application.chat_text import without_acknowledgment
from hr_ai.application.features.profile_update.tools import (
    PROFILE_UPDATE,
    asks_about_editable_profile_fields,
    editable_profile_fields,
    match_profile_field,
    valid_profile_email,
    valid_profile_phone,
    validate_profile_changes,
)
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.domain.errors import (
    IntegrationError,
    NotFoundError,
    ProfileVerificationError,
    RequestRejectedError,
    ValidationError,
)
from hr_ai.domain.services.profile_address import (
    ADDRESS_COMPONENTS,
    ADDRESS_FIELDS,
    parse_profile_address,
)

logger = logging.getLogger(__name__)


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
                or bool(
                    request
                    and request["field"].casefold().strip(".?!")
                    not in {"profile", "profile details", "contact details", "personal details"}
                )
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
        if (
            field in ADDRESS_FIELDS
            and services.settings.adapters.get("employee_repo") == "zoho_people"
        ):
            try:
                parse_profile_address(value or "")
            except ValueError:
                template = "; ".join(f"{label}:" for label in ADDRESS_COMPONENTS)
                return {
                    **waiting,
                    "response": (
                        f"Enter your **{labels[field]}** using the labels below. "
                        "Address line 2 is optional. Use the country and state shown in Zoho. "
                        "Separate fields with semicolons.\n\n" + template
                    ),
                }
        if not value or not value.strip():
            return {**waiting, "response": f"What is your new **{labels[field]}**?"}
        value = value.strip()
        if field in {"phone", "work_phone"} and not valid_profile_phone(
            value, mobile=field == "phone"
        ):
            minimum = 10 if field == "phone" else 7
            return {
                **waiting,
                "response": (
                    f"Enter a valid **{labels[field]}** with {minimum} to 15 digits. "
                    "Use a leading + if you include the country code."
                ),
            }
        if field == "personal_email" and not valid_profile_email(value):
            return {**waiting, "response": "Enter a valid **personal email address**."}
        try:
            validated = validate_profile_changes(services, {field: value.strip()})
        except ValidationError:
            return {
                **waiting,
                "response": (
                    f"That value is invalid or too long. Enter your new **{labels[field]}**."
                ),
            }
        confirmation = interrupt(
            {
                "kind": "profile_update_confirmation",
                "changes": validated,
                "labels": {field: labels[field]},
            }
        )
        approved = confirmation is True or (
            isinstance(confirmation, dict) and confirmation.get("approved") is True
        )
        if not approved:
            return {**cleared, "response": "The profile update was not applied."}
        try:
            updated = services.employee_repo.update_profile(state["employee_id"], validated)
        except (IntegrationError, NotFoundError, RuntimeError, ValueError) as exc:
            status = getattr(exc, "status_code", None)
            code = getattr(exc, "provider_code", None)
            logger.warning(
                "Profile update failed (field=%s, error=%s, status=%s, provider_code=%s)",
                field,
                type(exc).__name__,
                status,
                code,
            )
            if status == 403 or code in {"7037", "7039", "7040", "7031", "SECURITY_ERROR"}:
                response = (
                    f"Your Zoho People account doesn't have permission to update "
                    f"**{labels[field]}**. Ask your HR administrator to review your access."
                )
            elif code == "7013":
                response = (
                    f"Zoho People rejected the **{labels[field]}** update because it did not "
                    "recognize the field for this request. Ask your HR administrator to check "
                    "the field configuration and your role's access."
                )
            elif isinstance(exc, RequestRejectedError):
                response = f"Zoho People rejected the **{labels[field]}** update."
            elif isinstance(exc, ProfileVerificationError):
                response = (
                    f"Zoho People accepted the **{labels[field]}** update, but I couldn't verify "
                    "the saved value. Check your profile in Zoho People before retrying."
                )
            else:
                response = (
                    f"I couldn't determine the outcome of the **{labels[field]}** update. "
                    "Check your profile in Zoho People before retrying."
                )
            return {**cleared, "response": response}

        services.auditor.record(
            AuditEvent(
                employee_id=state["employee_id"],
                action="profile_update",
                details={"fields": sorted(validated)},
            )
        )
        return {**cleared, "response": f"Profile updated for {updated.name}: {labels[field]}."}

    return build_feature_subgraph(execute)
