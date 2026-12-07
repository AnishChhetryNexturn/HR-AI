from typing import Any

from hr_ai.application.features.compensation_resources.tools import (
    find_requested_resource,
    format_resource_response,
)
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        resource = find_requested_resource(services, state["message"])
        if resource is None:
            return {"response": "I couldn't identify a compensation resource. Please rephrase."}
        return {"response": format_resource_response(resource)}

    return build_feature_subgraph(execute)
