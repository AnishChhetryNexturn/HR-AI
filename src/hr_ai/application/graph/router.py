import json
from collections.abc import Collection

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
    intent_config["intents"] = {
        intent: config
        for intent, config in intent_config["intents"].items()
        if intent in allowed_intents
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
