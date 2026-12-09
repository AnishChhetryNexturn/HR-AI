from typing import Any

from hr_ai.application.features.compensation_resources.tools import (
    format_resource_response,
    load_resources,
)
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        destination_id = (state.get("structured_operation") or {}).get("destination_id")
        resource = load_resources(services.config_dir).get(destination_id or "")
        return {"response": format_resource_response(resource)}

    return build_feature_subgraph(execute)
