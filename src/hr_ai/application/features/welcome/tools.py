from hr_ai.application.attendance import current_attendance_time
from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.errors import IntegrationError, NotFoundError
from hr_ai.domain.ports.attendance_repo import RegularizationRepository


def welcome_message(services: RuntimeServices, employee_name: str) -> str:
    """Offer a concise, accurate list of the actions enabled in this workspace."""
    features = services.settings.features
    names = employee_name.split(maxsplit=1)
    first_name = names[0].replace("*", "") if names else ""
    greeting = f"Hi, **{first_name}**!" if first_name else "Hi there!"
    capabilities: list[str] = []
    if features.get("holidays", False):
        capabilities.append("**Holidays** - Check public and optional holiday dates.")
    if features.get("leave_data", False):
        capabilities.append(
            "**Leave records** - Check your balance or see the status of your requests."
        )
    if features.get("leave_request", False):
        capabilities.append("**Apply for leave** - Preview your dates, then confirm to submit.")
    # if features.get("attendance_action", False):
    #     capabilities.append(
    #         "**Attendance** - Check in or out with your location and confirmation."
    #     )
    if features.get("attendance_status", False):
        capabilities.append("**Attendance status** - See whether you're checked in or out today.")
    if features.get("attendance_regularization", False) and isinstance(
        services.attendance_repo, RegularizationRepository
    ):
        capabilities.append(
            "**Regularization** - Review and submit corrections for missed punches."
        )
    if features.get("profile_lookup", False):
        capabilities.append("**My profile** - See the details on your employee profile.")
    if features.get("profile_update", False):
        capabilities.append("**Profile** - Review and confirm changes to your contact details.")
    if not capabilities:
        return f"{greeting} I'm your HR assistant. What would you like help with?"

    actions = "\n".join(f"- {capability}" for capability in capabilities)
    return f"{greeting} I can help with\n\n{actions}\n\nWhat would you like help with?"


def welcome_attendance(services: RuntimeServices, employee_id: str) -> dict[str, str] | None:
    if not services.settings.features.get("attendance_status", False):
        return None
    now = current_attendance_time(services)
    day = now.date()
    try:
        entries = services.attendance_repo.get_entries(employee_id, day, day)
    except NotFoundError:
        entries = []
    except (IntegrationError, RuntimeError, ValueError):
        return {"date": day.isoformat(), "status": "Attendance unavailable"}

    def latest(field: str) -> str:
        punches = [
            stamp.astimezone(now.tzinfo) if stamp.tzinfo else stamp.replace(tzinfo=now.tzinfo)
            for entry in entries
            if entry.attendance_date == day and (stamp := getattr(entry, field)) is not None
        ]
        return max(punches).strftime("%H:%M") if punches else "Not recorded"

    return {
        "date": day.isoformat(),
        "check_in": latest("check_in"),
        "check_out": latest("check_out"),
    }
