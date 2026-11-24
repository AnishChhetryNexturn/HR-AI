import json
from collections.abc import Collection
from typing import Any

from hr_ai.application.graph.state import GraphState
from hr_ai.application.runtime import RuntimeServices


def route_intent(
    state: GraphState,
    services: RuntimeServices,
    allowed_intents: Collection[str],
) -> dict[str, str]:
    """Route the current message using configured examples and a selected LLM role."""
    examples_path = services.config_dir / "intents.yaml"
    import yaml

    with examples_path.open(encoding="utf-8") as file:
        intent_config = yaml.safe_load(file)
    if not isinstance(intent_config, dict) or not isinstance(intent_config.get("intents"), dict):
        raise ValueError(f"Intent configuration {examples_path} must define an intents mapping")
    all_intents: dict[str, Any] = intent_config["intents"]
    direct_match = _match_direct_example(state["message"], all_intents)
    if direct_match is not None:
        intent, config = direct_match
        if intent in allowed_intents:
            return {"intent": intent}
        unavailable_response = config.get("unavailable_response")
        if isinstance(unavailable_response, str) and unavailable_response.strip():
            return {"intent": "out_of_scope", "response": unavailable_response.strip()}
        return {"intent": "out_of_scope"}
    intent_config["intents"] = {
        intent: config for intent, config in all_intents.items() if intent in allowed_intents
    }
    prompt_path = services.config_dir / "prompts" / "router.md"
    template = prompt_path.read_text(encoding="utf-8")
    history_limit = services.settings.conversation_history_limit
    history = state.get("conversation", [])
    recent_history = history[-history_limit:] if history_limit else []
    prompt = (
        f"{template}\nINTENT_EXAMPLES: {json.dumps(intent_config, ensure_ascii=True)}"
        f"\nCONVERSATION_HISTORY: {json.dumps(recent_history, ensure_ascii=False)}"
        f"\nCURRENT_USER_MESSAGE_JSON: {json.dumps({'message': state['message']})}"
    )
    intent = services.llm.generate("router", prompt).strip()
    return {"intent": intent if intent in allowed_intents else "out_of_scope"}


def _match_direct_example(
    message: str,
    intents: dict[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    normalized_message = _normalize(message)
    for intent, config in intents.items():
        if not isinstance(config, dict):
            continue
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
