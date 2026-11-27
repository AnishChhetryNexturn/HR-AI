import json
import re
from collections.abc import Collection
from typing import Any

from hr_ai.application.features.attendance_regularization.details import is_follow_up
from hr_ai.application.graph.state import GraphState
from hr_ai.application.request_history import is_status_follow_up, requested_statuses
from hr_ai.application.runtime import RuntimeServices


def route_intent(
    state: GraphState,
    services: RuntimeServices,
    allowed_intents: Collection[str],
) -> dict[str, Any]:
    """Route the current message using configured examples and a selected LLM role."""
    examples_path = services.config_dir / "intents.yaml"
    import yaml

    with examples_path.open(encoding="utf-8") as file:
        intent_config = yaml.safe_load(file)
    if not isinstance(intent_config, dict) or not isinstance(intent_config.get("intents"), dict):
        raise ValueError(f"Intent configuration {examples_path} must define an intents mapping")
    all_intents: dict[str, Any] = intent_config["intents"]
    message = state["message"]
    pending = state.get("pending_action", "")
    cleared_draft: dict[str, Any] = {
        "pending_action": "",
        "pending_leave_message": "",
        "pending_regularization": {},
    }
    if is_status_follow_up(message):
        history = state.get("previous_request_history", "")
        if history in {"leave_data", "attendance_regularization"} and history in allowed_intents:
            return {"intent": history, **cleared_draft}
        return {
            "intent": "out_of_scope",
            "response": "Do you mean leave requests or attendance regularization requests?",
            "pending_action": "",
            "pending_leave_message": "",
            "pending_regularization": {},
        }
    if requested_statuses(message):
        normalized = _normalize(message)
        if re.search(
            r"\b(?:show|list|view|check|see|find|requests?)\b", normalized
        ) and not re.search(r"\b(?:apply|submit|create|file|cancel)\b", normalized):
            if (
                re.search(r"\bregulari[sz]ation\b", normalized)
                and "attendance_regularization" in allowed_intents
            ):
                return {"intent": "attendance_regularization", **cleared_draft}
            if re.search(r"\bleave\b", normalized) and "leave_data" in allowed_intents:
                return {"intent": "leave_data", **cleared_draft}

    if (
        pending == "attendance_regularization"
        and pending in allowed_intents
        and is_follow_up(message)
    ):
        return {"intent": pending}
    if pending == "leave_request" and _normalize(message) in {"cancel", "never mind"}:
        return {
            "intent": "out_of_scope",
            "response": "I cleared your leave draft.",
            "pending_action": "",
            "pending_leave_message": "",
            "pending_regularization": {},
        }
    direct_match = _match_direct_example(message, all_intents)
    if direct_match is not None:
        intent, config = direct_match
        if intent in allowed_intents:
            pending_action = state.get("pending_action", "")
            is_pending_follow_up = (
                pending_action == "leave_request"
                and intent == "leave_request"
                or pending_action == "leave_cancel"
                and intent == "leave_request"
                and _looks_like_leave_cancel_follow_up(state["message"])
            )
            return {
                "intent": intent,
                "pending_action": (pending if intent == pending else ""),
                "pending_leave_message": (
                    state.get("pending_leave_message", "") if is_pending_follow_up else ""
                ),
                "pending_regularization": (
                    state.get("pending_regularization", {}) if intent == pending else {}
                ),
            }
        unavailable_response = config.get("unavailable_response")
        if isinstance(unavailable_response, str) and unavailable_response.strip():
            return {
                "intent": "out_of_scope",
                "response": unavailable_response.strip(),
                "pending_action": "",
                "pending_leave_message": "",
            }
        return {
            "intent": "out_of_scope",
            "pending_action": "",
            "pending_leave_message": "",
            "pending_regularization": {},
        }
    if "leave_request" in allowed_intents:
        if state.get("pending_action") == "leave_cancel":
            return {"intent": "leave_request"}
        if state.get("pending_action") == "leave_request" and _looks_like_leave_follow_up(
            state["message"], services
        ):
            return {"intent": "leave_request"}
    intent_config["intents"] = {
        intent: config for intent, config in all_intents.items() if intent in allowed_intents
    }
    prompt_path = services.config_dir / "prompts" / "router.md"
    template = prompt_path.read_text(encoding="utf-8")
    history_limit = services.settings.conversation_history_limit
    conversation_history = state.get("conversation", [])
    recent_history = conversation_history[-history_limit:] if history_limit else []
    prompt = (
        f"{template}\nINTENT_EXAMPLES: {json.dumps(intent_config, ensure_ascii=True)}"
        f"\nPENDING_WORKFLOW: {pending}"
        f"\nCONVERSATION_HISTORY: {json.dumps(recent_history, ensure_ascii=False)}"
        f"\nCURRENT_USER_MESSAGE_JSON: {json.dumps({'message': state['message']})}"
    )
    intent = services.llm.generate("router", prompt).strip()
    resolved_intent = intent if intent in allowed_intents else "out_of_scope"
    return {
        "intent": resolved_intent,
        "pending_action": (pending if resolved_intent == pending else ""),
        "pending_leave_message": (
            state.get("pending_leave_message", "") if resolved_intent == "leave_request" else ""
        ),
        "pending_regularization": (
            state.get("pending_regularization", {}) if resolved_intent == pending else {}
        ),
    }


def _looks_like_leave_follow_up(message: str, services: RuntimeServices) -> bool:
    if re.search(
        r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{4}|"
        r"today|tomorrow|morning|afternoon|first half|second half|"
        r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
        r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|"
        r"dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?|"
        r"\d{1,2}(?:st|nd|rd|th)?\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|"
        r"apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|"
        r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?))\b",
        message,
        re.IGNORECASE,
    ):
        return True
    mappings = services.settings.zoho.get("leave_type_names", {})
    terms = [category.replace("_", " ") for category in services.leave_rules.leave_categories]
    if isinstance(mappings, dict):
        terms.extend(value for value in mappings.values() if isinstance(value, str))
    normalized_message = _normalize(message)
    has_type = any(term and _normalize(term) in normalized_message for term in terms)
    return has_type and len(message.split()) <= 5


def _looks_like_leave_cancel_follow_up(message: str) -> bool:
    return bool(
        re.search(r"\b(?:cancel|withdraw|revoke)\b", message, re.IGNORECASE)
        or re.search(r"\b(?:reference|request\s+id|id)\s*[:#]?\s*[\w-]+\b", message, re.I)
        or re.search(r"\bmock-\d+\b", message, re.IGNORECASE)
    )


def _match_direct_example(
    message: str,
    intents: dict[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    normalized_message = _normalize(message)
    for intent, config in intents.items():
        if not isinstance(config, dict):
            continue
        exact_examples = config.get("exact_examples", [])
        if isinstance(exact_examples, list) and any(
            isinstance(example, str) and _normalize(example) == normalized_message
            for example in exact_examples
        ):
            return intent, config
        direct_examples = config.get("direct_examples", [])
        if not isinstance(direct_examples, list):
            continue
        for example in direct_examples:
            normalized_example = _normalize(example) if isinstance(example, str) else ""
            if normalized_example and (
                normalized_message == normalized_example
                or normalized_message.startswith(f"{normalized_example} ")
            ):
                return intent, config
    return None


def _normalize(value: str) -> str:
    return " ".join(
        "".join(character.casefold() if character.isalnum() else " " for character in value).split()
    )
