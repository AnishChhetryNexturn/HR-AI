from hr_ai.application.runtime import RuntimeServices


def welcome_message(services: RuntimeServices) -> str:
    """Offer a concise, accurate list of the actions enabled in this workspace."""
    features = services.settings.features
    capabilities: list[str] = []
    if features.get("policy_qa", False):
        capabilities.append("answer HR policy questions")
    if features.get("leave_data", False):
        capabilities.append("check leave balances and existing requests")
    if features.get("leave_request", False):
        capabilities.append(
            "request leave for one or more days and cancel eligible future requests after "
            "your confirmation"
        )
    if features.get("attendance_action", False):
        capabilities.append(
            "submit check-in or check-out punches using your location after confirmation"
        )
    if features.get("profile_update", False):
        capabilities.append("help update your profile after you review and confirm the change")
    if not capabilities:
        return (
            "Hi! I'm your HR assistant. I can help with the HR services enabled for your "
            "organization. What would you like help with?"
        )
    actions = "; ".join(capabilities)
    return f"Hi! I'm your HR assistant. I can {actions}. What would you like help with?"
