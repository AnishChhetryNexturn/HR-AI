import json

from hr_ai.application.graph.state import GraphState
from hr_ai.application.runtime import RuntimeServices


def route_intent(state: GraphState, services: RuntimeServices) -> dict[str, str]:
    """Route the current message using configured examples and a selected LLM role."""
    examples_path = services.config_dir / "intents.yaml"
    import yaml

    with examples_path.open(encoding="utf-8") as file:
        intent_config = yaml.safe_load(file)
    prompt_path = services.config_dir / "prompts" / "router.md"
    template = prompt_path.read_text(encoding="utf-8")
    prompt = (
        f"{template}\nINTENT_EXAMPLES: {json.dumps(intent_config, ensure_ascii=True)}"
        f"\nUSER_MESSAGE: {state['message']}"
    )
    intent = services.llm.generate("router", prompt).strip()
    return {"intent": intent}
