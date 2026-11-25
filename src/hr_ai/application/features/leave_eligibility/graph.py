import re
from typing import Any

from hr_ai.application.features.leave_eligibility.tools import check_eligibility
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        message = state["message"]
        leave_type = _leave_type(message, services)
        if leave_type is None:
            return {
                "response": (
                    f"Which leave type should I check? Choose from {_leave_options(services)}."
                )
            }
        requested_days = 1.0
        match = re.search(r"\b(\d+(?:\.\d+)?)\s*days?\b", message, re.IGNORECASE)
        if match:
            requested_days = float(match.group(1))
        result = check_eligibility(services, state["employee_id"], leave_type, requested_days)
        available = float(result["available_days"])
        label = _display_leave_type(services, leave_type)
        if result["eligible"] is True:
            response = (
                f"Yes. You have enough {label} for "
                f"{requested_days:g} day(s). Your available balance is {available:g} day(s). "
                "This checks eligibility only; tell me the dates if you'd like to apply."
            )
        else:
            response = (
                f"You don't have enough {label} for "
                f"{requested_days:g} day(s). Your available balance is {available:g} day(s). "
                f"{result['reason']}"
            )
        return {"response": response}

    return build_feature_subgraph(execute)


def _leave_type(message: str, services: RuntimeServices) -> str | None:
    mappings = services.settings.zoho.get("leave_type_names", {})
    options: list[tuple[int, str]] = []
    for category in services.leave_rules.leave_categories:
        names = [category.replace("_", " ")]
        if isinstance(mappings, dict) and isinstance(mappings.get(category), str):
            names.append(mappings[category])
        for name in names:
            if re.search(rf"\b{re.escape(name)}\b", message, re.IGNORECASE):
                options.append((len(name), category))
    return max(options)[1] if options else None


def _leave_options(services: RuntimeServices) -> str:
    mappings = services.settings.zoho.get("leave_type_names", {})
    names = [
        mappings.get(category, category.replace("_", " ")).title()
        if isinstance(mappings, dict)
        else category.replace("_", " ").title()
        for category in services.leave_rules.leave_categories
    ]
    return ", ".join(names)


def _display_leave_type(services: RuntimeServices, leave_type: str) -> str:
    mappings = services.settings.zoho.get("leave_type_names", {})
    mapped = mappings.get(leave_type) if isinstance(mappings, dict) else None
    return mapped if isinstance(mapped, str) else leave_type.replace("_", " ").title()
