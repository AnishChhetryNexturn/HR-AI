from typing import Any

from langgraph.graph import END, StateGraph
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
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.domain.errors import (
    IntegrationError,
    NotFoundError,
    ProfileVerificationError,
    RequestRejectedError,
    ValidationError,
)
from hr_ai.domain.ports.employee_repo import ReportingLeadOptions
from hr_ai.domain.services.profile_address import (
    ADDRESS_COMPONENTS,
    ADDRESS_FIELDS,
    parse_profile_address,
)
from hr_ai.domain.services.reporting_leads import REPORTING_LEAD_FIELDS, match_reporting_leads


def build_graph(services: RuntimeServices) -> Any:
    def resolve_reporting_lead(employee_id: str, field: str, value: str) -> dict[str, str]:
        repository = services.employee_repo
        if not isinstance(repository, ReportingLeadOptions):
            raise IntegrationError("Reporting lookup is unavailable")
        options = repository.get_reporting_lead_options(employee_id, field)
        return match_reporting_leads(options, value, field=field)

    def execute(state: GraphState) -> dict[str, Any]:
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
            elif pending in REPORTING_LEAD_FIELDS and field in {None, pending}:
                field, value = pending, message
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
            if field in REPORTING_LEAD_FIELDS:
                return {
                    **waiting,
                    "response": f"Enter the name of your new **{labels[field]}**. "
                    "You can also enter the work email for Reporting Lead or the employee "
                    "number for Project Lead.",
                }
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
        if field in REPORTING_LEAD_FIELDS:
            try:
                matches = resolve_reporting_lead(state["employee_id"], field, value)
            except (IntegrationError, RuntimeError):
                return {
                    **waiting,
                    "response": (
                        f"I couldn't load the **{labels[field]}** choices from Zoho People. "
                        "Please try again."
                    ),
                }
            if not matches:
                return {
                    **waiting,
                    "response": f"I couldn't find a matching **{labels[field]}** in Zoho People. "
                    "Check the spelling or enter a more complete name.",
                }
            if len(matches) > 1:
                choices = "\n".join(
                    f"- {label} (option ID {option_id})"
                    for option_id, label in list(matches.items())[:10]
                )
                guidance = (
                    "\n\nShowing the first 10 matches. Enter more of the name to narrow the list."
                    if len(matches) > 10
                    else ""
                )
                return {
                    **waiting,
                    "response": f"I found several matches for **{labels[field]}**. "
                    f"Reply with the option ID or copy the name or email you want.\n\n{choices}"
                    f"{guidance}",
                }
            option_id, display_value = next(iter(matches.items()))
            return {
                "reporting_lead_preview": {
                    "field": field,
                    "label": labels[field],
                    "id": option_id,
                    "value": display_value,
                },
            }
        return confirm(state, field, labels[field], validated, validated)

    def confirm(
        state: GraphState,
        field: str,
        label: str,
        validated: dict[str, str],
        preview: dict[str, str],
    ) -> dict[str, str]:
        cleared = {"pending_action": "", "awaiting_detail": ""}
        confirmation = interrupt(
            {
                "kind": "profile_update_confirmation",
                "changes": preview,
                "labels": {field: label},
            }
        )
        approved = confirmation is True or (
            isinstance(confirmation, dict) and confirmation.get("approved") is True
        )
        if not approved:
            return {**cleared, "response": "The profile update was not applied."}
        employee_id = state["employee_id"]
        try:
            previous = services.employee_repo.get_employee(employee_id).attributes.get(field)
        except (IntegrationError, NotFoundError, RuntimeError, ValueError):
            previous = None
        try:
            updated = services.employee_repo.update_profile(employee_id, validated)
        except ValidationError as exc:
            return {
                "pending_action": "profile_update",
                "awaiting_detail": field,
                "response": f"{exc}. Choose another {label}.",
            }
        except (IntegrationError, NotFoundError, RuntimeError, ValueError) as exc:
            status = getattr(exc, "status_code", None)
            code = getattr(exc, "provider_code", None)
            if status == 403 or code in {"7037", "7039", "7040", "7031", "SECURITY_ERROR"}:
                response = (
                    f"Zoho People rejected the **{label}** update because your role "
                    "doesn't have permission to make this change. "
                    "Please contact HR for further clarification."
                )
            elif field in REPORTING_LEAD_FIELDS and isinstance(exc, RequestRejectedError):
                response = (
                    f"Zoho People rejected the **{label}** update. "
                    "Check the form in Zoho People for the validation details, "
                    "or contact HR for clarification."
                )
            elif code == "7013" or isinstance(exc, RequestRejectedError):
                response = (
                    f"Zoho People rejected the **{label}** update. "
                    "Your role may not have permission to make this change. "
                    "Please contact HR for further clarification."
                )
            elif isinstance(exc, ProfileVerificationError):
                response = (
                    f"Zoho People accepted the **{label}** update, but I couldn't verify "
                    "the saved value. Check your profile in Zoho People before retrying."
                )
            else:
                response = (
                    f"I couldn't determine the outcome of the **{label}** update. "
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
        saved = updated.attributes.get(field) or preview[field]
        return {
            **cleared,
            "response": (
                f"**{label.capitalize() if field not in REPORTING_LEAD_FIELDS else label} updated**"
                f"\n\n- **Previous** — {previous or 'Unavailable'}"
                f"\n- **Updated** — {saved}"
            ),
        }

    def confirm_reporting_lead(state: GraphState) -> dict[str, Any]:
        selection = state["reporting_lead_preview"]
        field = selection["field"]
        result = confirm(
            state, field, selection["label"], {field: selection["id"]}, {field: selection["value"]}
        )
        return {**result, "reporting_lead_preview": {}}

    graph = StateGraph(GraphState)
    graph.add_node("execute", execute)
    graph.add_node("confirm_reporting_lead", confirm_reporting_lead)
    graph.set_entry_point("execute")
    graph.add_conditional_edges(
        "execute",
        lambda state: "confirm_reporting_lead" if state.get("reporting_lead_preview") else END,
        {"confirm_reporting_lead": "confirm_reporting_lead", END: END},
    )
    graph.add_edge("confirm_reporting_lead", END)
    return graph.compile()
