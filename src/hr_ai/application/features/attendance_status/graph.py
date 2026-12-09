import re
from typing import Any

from hr_ai.application.attendance import current_attendance_time
from hr_ai.application.features.attendance_status.absences import asks_for_absences, lookup_absences
from hr_ai.application.features.attendance_status.loss_of_pay import lookup_loss_of_pay
from hr_ai.application.graph.state import GraphState
from hr_ai.application.registry import build_feature_subgraph
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.errors import NotFoundError


def build_graph(services: RuntimeServices) -> Any:
    def execute(state: GraphState) -> dict[str, Any]:
        now = current_attendance_time(services)
        day = now.date()
        if state.get("structured_operation", {}).get("operation") == "attendance.lop":
            return lookup_loss_of_pay(state, services, day)
        if state.get("structured_operation", {}).get("operation") == "attendance.absences" or (
            asks_for_absences(state["message"])
        ):
            return lookup_absences(state, services, day)
        try:
            entries = services.attendance_repo.get_entries(state["employee_id"], day, day)
        except NotFoundError:
            return {"response": "I couldn't find your attendance record for today."}

        punches = []
        for entry in entries:
            if entry.attendance_date != day:
                continue
            for label, value in (("Checked in", entry.check_in), ("Checked out", entry.check_out)):
                if value is not None:
                    local = (
                        value.astimezone(now.tzinfo)
                        if value.tzinfo
                        else value.replace(tzinfo=now.tzinfo)
                    )
                    punches.append((local, label))

        if not punches:
            return {"response": "I don't see a recorded check-in or check-out for you today."}

        timestamp, label = max(punches)
        checked_in = label == "Checked in"
        asked = re.search(
            r"\bam i (?:currently )?(?:checked[ -](in|out)|on shift)\b",
            state["message"],
            re.IGNORECASE,
        )
        opener = ""
        if asked and not re.search(r"\bor\b", state["message"], re.IGNORECASE):
            asked_in = (asked.group(1) or "in").lower() == "in"
            opener = "Yes, " if asked_in == checked_in else "No, "
        subject = "you're" if opener else "You're"
        punch = "check-in" if checked_in else "check-out"
        return {
            "response": (
                f"{opener}{subject} **{label.lower()}** based on today's attendance. "
                f"Your latest {punch} was recorded at **{timestamp:%H:%M}**."
            )
        }

    return build_feature_subgraph(execute)
