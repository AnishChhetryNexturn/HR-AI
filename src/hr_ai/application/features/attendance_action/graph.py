from typing import Any

from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices


def build_graph(_services: RuntimeServices) -> Any:
    return build_feature_subgraph(
        lambda _state: {"response": "Use Zoho People to check in or out."}
    )


# Direct attendance punch submission is disabled.
# from datetime import datetime
# from typing import Any, Literal

# from langgraph.types import interrupt
# from pydantic import ValidationError

# from hr_ai.application.features.attendance_action.tools import record_attendance_punch
# from hr_ai.application.graph.state import GraphState
# from hr_ai.application.registry import build_feature_subgraph
# from hr_ai.application.runtime import RuntimeServices
# from hr_ai.domain.entities.attendance import AttendanceLocation
# from hr_ai.domain.errors import ConflictError, NotFoundError


# def build_graph(services: RuntimeServices) -> Any:
#     def execute(state: GraphState) -> dict[str, Any]:
#         punch_type = _punch_type(state["message"])
#         if punch_type is None:
#             return {
#                 "response": "Would you like me to check you in or check you out?",
#                 "pending_action": "",
#             }
#         confirmation = interrupt(
#             {
#                 "kind": "attendance_confirmation",
#                 "punch_type": punch_type,
#             }
#         )
#         approved = confirmation is True or (
#             isinstance(confirmation, dict) and confirmation.get("approved") is True
#         )
#         if not approved:
#             return {"response": "No attendance punch was submitted.", "pending_action": ""}
#         if not isinstance(confirmation, dict):
#             return {
#                 "response": (
#                     "I need your confirmed current location to submit an attendance punch."
#                 ),
#                 "pending_action": "",
#             }
#         try:
#             location = AttendanceLocation.model_validate(confirmation.get("location"))
#             entry = record_attendance_punch(
#                 services,
#                 state["employee_id"],
#                 punch_type,
#                 location,
#             )
#         except (ValidationError, ValueError) as exc:
#             return {"response": str(exc), "pending_action": ""}
#         except ConflictError as exc:
#             return {"response": str(exc), "pending_action": ""}
#         except NotFoundError:
#             return {
#                 "response": "I couldn't access your attendance record. Please contact HR.",
#                 "pending_action": "",
#             }
#         return {"response": _punch_message(punch_type, entry.check_in, entry.check_out)}

#     return build_feature_subgraph(execute)


# def _punch_type(message: str) -> Literal["check_in", "check_out"] | None:
#     lowered = message.casefold().replace("-", " ")
#     check_in = any(
#         phrase in lowered for phrase in ("check me in", "check in", "clock in", "start my shift")
#     )
#     check_out = any(
#         phrase in lowered for phrase in ("check me out", "check out", "clock out", "end my shift")
#     )
#     if check_in == check_out:
#         return None
#     return "check_in" if check_in else "check_out"


# def _punch_message(
#     punch_type: Literal["check_in", "check_out"],
#     check_in: datetime | None,
#     check_out: datetime | None,
# ) -> str:
#     label = "checked in" if punch_type == "check_in" else "checked out"
#     timestamp = check_in if punch_type == "check_in" else check_out
#     if timestamp is None:
#         return (
#             "I couldn't verify the attendance punch in Zoho People. "
#             "Check your records before retrying."
#         )
#     return (
#         f"You're {label}. The punch was recorded and verified at "
#         f"**{timestamp.strftime('%I:%M %p')}**."
#     )
