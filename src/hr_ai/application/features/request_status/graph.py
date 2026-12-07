import re
from datetime import date
from typing import Any

from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.request_history import bare_request_id
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.errors import IntegrationError, NotFoundError
from hr_ai.domain.ports.attendance_repo import RegularizationStatusRepository


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        message = state["message"].casefold()
        previous = state.get("last_submitted_request", {})
        reference = re.search(
            r"\b(?:request(?:\s+id)?|reference|status\s+of)\s*[#:]*\s*"
            r"((?:[a-z]+-)?\d[\w-]*)\b",
            state["message"],
            re.IGNORECASE,
        )
        named_services = [
            service
            for service, pattern in (
                ("leave", r"\bleave\b"),
                ("regularization", r"\bregulari[sz]ation\b"),
            )
            if re.search(pattern, message)
        ]
        if len(named_services) > 1:
            return {"response": "Which request should I check, leave or regularization?"}
        operation = state.get("structured_operation", {})
        inferred_service = operation.get("service")
        continuing = state.get("pending_action") == "request_status"
        explicit_id = reference.group(1) if reference else bare_request_id(state["message"])
        model_id = operation.get("request_id")
        if (
            not explicit_id
            and model_id
            and re.search(rf"(?<![\w-]){re.escape(model_id)}(?![\w-])", state["message"])
        ):
            explicit_id = model_id

        if not explicit_id and continuing:
            explicit_id = state.get("pending_status_id") or None
        conflict_ids = state.get("leave_conflict_ids", [])
        service = (
            named_services[0]
            if named_services
            else (state.get("pending_status_service", "") if continuing else "")
        )
        if conflict_ids and service in {"", "leave"}:
            if explicit_id in conflict_ids or not explicit_id and len(conflict_ids) == 1:
                service, explicit_id = "leave", explicit_id or conflict_ids[0]
            elif not explicit_id:
                ids = ", ".join(f"**{value}**" for value in conflict_ids)
                return {
                    "response": f"Which overlapping leave request should I check? {ids}",
                    "pending_action": "request_status",
                    "awaiting_detail": "request_id",
                }
        if not service:
            service = (
                previous.get("service", "")
                if not explicit_id or explicit_id == previous.get("id")
                else inferred_service or ""
            )
        request_id = explicit_id or (
            previous.get("id", "") if service == previous.get("service") else ""
        )
        latest_leave = (
            service == "leave"
            and not explicit_id
            and bool(re.search(r"\b(?:last|latest|most recent)\b", message))
        )
        if not service or (not request_id and not latest_leave):
            return {
                "response": (
                    "Is that a leave or regularization request?"
                    if request_id
                    else "What is the request ID?"
                    if service
                    else "Which request should I check? Share its type and request ID."
                ),
                "pending_action": "request_status",
                "awaiting_detail": "request_service" if request_id else "request_id",
                "pending_status_id": request_id or "",
                "pending_status_service": service,
            }

        employee_id = state["employee_id"]
        try:
            if service == "leave":
                if latest_leave:
                    requests = services.leave_repo.get_requests(employee_id)
                    if not requests:
                        return {
                            "response": "You have no leave requests in the available history.",
                            "pending_action": "",
                        }
                    request = max(
                        enumerate(requests),
                        key=lambda item: (item[1].requested_on or date.min, item[0]),
                    )[1]
                    request_id = request.request_id or ""
                else:
                    request = services.leave_repo.get_request(employee_id, request_id)
                status = request.status or "Unavailable"
            else:
                repository = services.attendance_repo
                if not isinstance(repository, RegularizationStatusRepository):
                    return {"response": "I need a Zoho People connection to check that request."}
                status = repository.get_regularization_request(employee_id, request_id).status
        except NotFoundError:
            return {
                "response": "I couldn't find that request in your account. Check the request ID.",
                "pending_action": "",
            }
        except (IntegrationError, RuntimeError):
            return {
                "response": "I couldn't check the request in Zoho People right now. Try again.",
                "pending_action": "",
            }
        label = "Leave" if service == "leave" else "Regularization"
        reference_text = f" **{request_id}**" if request_id else ""
        return {
            "response": f"{label} request{reference_text} is currently **{status}**.",
            "pending_action": "",
        }

    return build_feature_subgraph(execute)
