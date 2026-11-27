from typing import Any

from langgraph.types import interrupt
from pydantic import ValidationError

from hr_ai.application.attendance_regularization import (
    RegularizationConfirmation,
    RegularizationRangeConfirmation,
    prepare_correction,
    prepare_range,
)
from hr_ai.application.features.attendance_action.tools import current_attendance_time
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.errors import ConflictError, NotFoundError
from hr_ai.domain.ports.attendance_repo import RegularizationRepository


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, str]:
        repository = services.attendance_repo
        if not isinstance(repository, RegularizationRepository):
            return {"response": "Attendance regularization requires a Zoho People connection."}

        payload = interrupt({"kind": "regularization_confirmation"})
        if not isinstance(payload, dict) or payload.get("approved") is not True:
            return {"response": "No regularization request was submitted."}
        if payload.get("confirmed") is not True:
            return {"response": "Preview and confirm your correction before submitting."}

        employee_id = state["employee_id"]
        try:
            now = current_attendance_time(services)
            if "window" in payload:
                batch = RegularizationRangeConfirmation.model_validate(payload)
                current = prepare_range(repository, employee_id, batch.window, batch.punches, now)
                expected = batch.expected
                window = batch.window
            else:
                single = RegularizationConfirmation.model_validate(payload)
                current = [prepare_correction(repository, employee_id, single.punch, now)]
                expected = [single.expected]
                window = None
            if current != expected:
                raise ConflictError("Attendance changed. Review and confirm a fresh preview.")
            result = repository.submit_regularization(employee_id, current, window=window)
        except ValidationError:
            return {"response": "The correction details were invalid. Start a fresh preview."}
        except (ConflictError, ValueError) as exc:
            return {"response": str(exc)}
        except NotFoundError:
            return {"response": "I couldn't access your attendance record. Please contact HR."}
        return {
            "response": (
                f"Regularization request {result.request_id} was submitted and verified. "
                f"Zoho People status is {result.status}."
            )
        }

    return build_feature_subgraph(execute)
