from typing import Any

from hr_ai.application.features.leave_data.tools import format_leave_data, get_leave_data
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        balances, requests = get_leave_data(services, state["employee_id"])
        return {"response": format_leave_data(services, balances, requests)}

    return build_feature_subgraph(execute)
