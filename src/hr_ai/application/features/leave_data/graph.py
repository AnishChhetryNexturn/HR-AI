import re
from typing import Any

from hr_ai.application.features.leave_data.tools import format_leave_balances, format_leave_requests
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.request_history import matches_status, requested_statuses, status_label
from hr_ai.application.runtime import RuntimeServices


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        employee_id = state["employee_id"]
        details = state.get("structured_operation", {})
        operation = details.get("operation")
        filters = set(details.get("statuses", [])) or requested_statuses(state["message"])
        if operation == "leave.balance":
            return {
                "response": format_leave_balances(
                    services, employee_id, details.get("leave_type"), state["message"]
                )
            }
        if (
            operation == "leave.history"
            or filters
            or re.search(
                r"\b(?:requests?|applications?|history|status|pending|approved|rejected|"
                r"cancelled|canceled|applied|submitted)\b",
                state["message"],
                re.IGNORECASE,
            )
        ):
            requests = [
                item
                for item in services.leave_repo.get_requests(employee_id)
                if matches_status(item.status, filters)
            ]
            response = (
                f"I found no **{status_label(filters)}** leave requests."
                if filters and not requests
                else format_leave_requests(requests)
            )
            return {"response": response, "request_history": "leave_data"}
        return {"response": format_leave_balances(services, employee_id, message=state["message"])}

    return build_feature_subgraph(execute)
