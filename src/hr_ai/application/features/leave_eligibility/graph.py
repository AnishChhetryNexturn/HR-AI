import json
from typing import Any

from hr_ai.application.features.leave_eligibility.tools import check_eligibility
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        message = state["message"].lower()
        leave_type = next(
            (name for name in services.leave_rules.leave_categories if name in message),
            next(iter(services.leave_rules.leave_categories)),
        )
        requested_days = 1.0
        for token in message.split():
            try:
                requested_days = float(token)
                break
            except ValueError:
                continue
        result = check_eligibility(services, state["employee_id"], leave_type, requested_days)
        return {"response": json.dumps(result, sort_keys=True)}

    return build_feature_subgraph(execute)
