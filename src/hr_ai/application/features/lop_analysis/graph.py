import json
from typing import Any

from hr_ai.application.features.lop_analysis.tools import analyze_lop
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        estimate = analyze_lop(services, state["employee_id"])
        return {"response": json.dumps(estimate, sort_keys=True)}

    return build_feature_subgraph(execute)
