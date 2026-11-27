from typing import Any

from hr_ai.application.features.welcome.tools import welcome_message
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        employee = state.get("employee")
        return {"response": welcome_message(services, employee.name if employee else "")}

    return build_feature_subgraph(execute)
