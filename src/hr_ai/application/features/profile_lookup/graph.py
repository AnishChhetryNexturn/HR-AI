from typing import Any

from hr_ai.application.features.profile_update.tools import PROFILE_FIELD_LABELS
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices


def build_graph(_services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        employee = state["employee"]
        fields = {
            "name": ("Name", employee.name),
            "employee_id": ("Employee ID", employee.employee_id),
            "email": ("Work email", employee.email),
            "department": ("Department", employee.department),
            "job_title": ("Job title", employee.job_title),
            "manager_id": ("Manager ID", employee.manager_id),
            **{
                key: (label.capitalize(), employee.attributes.get(key))
                for key, label in PROFILE_FIELD_LABELS.items()
            },
            "emergency_contact": (
                "Emergency contact",
                employee.attributes.get("emergency_contact"),
            ),
        }
        field = state.get("structured_operation", {}).get("field")
        if field in fields:
            label, value = fields[field]
            response = (
                f"**{label}** \u00b7 {' '.join(value.split())}"
                if value and value.strip()
                else f"Your profile has no **{label.lower()}** on file."
            )
        else:
            lines = [
                f"- **{label}** \u00b7 "
                f"{' '.join((value or '').split()) or 'Not on file'}"
                for key, (label, value) in fields.items()
                if key == "personal_email" or (value and value.strip())
            ]
            response = "Here are the details on your signed-in profile.\n\n" + "\n".join(lines)
        return {"response": response}

    return build_feature_subgraph(execute)
