import re
from typing import Any

from hr_ai.application.graph.router import route_intent
from hr_ai.application.graph.state import GraphState
from hr_ai.application.hr_contacts import contact_reply
from hr_ai.application.registry import FeatureRegistry, feature_package_path
from hr_ai.application.runtime import RuntimeServices

_GREETING = re.compile(
    r"^\s*(good morning|good afternoon|good evening|(?:hi|hello|hey)(?: there)?)\b",
    re.IGNORECASE,
)


def load_employee_context(state: GraphState, services: RuntimeServices) -> dict[str, Any]:
    """Load verified employee context and clear per-turn outputs without clearing history."""
    employee = services.employee_repo.get_employee(state["employee_id"])
    original = state["message"]
    greeting = _GREETING.match(original)
    request = original[greeting.end() :].lstrip(" ,.!?:;\u2013\u2014-\t\r\n") if greeting else ""
    return {
        "employee": employee,
        "original_message": original,
        "message": request or original,
        "greeting": f"{greeting.group(1).capitalize()}!" if greeting and request else "",
        "intent": "",
        "previous_operation": state.get("structured_operation", {}).get("operation", ""),
        "structured_operation": {},
        "response": "",
        "citations": [],
        "ensure_passed": False,
        "pending_changes": {},
        "previous_request_history": state.get("request_history", ""),
        "request_history": "",
    }


def ensure_response(state: GraphState) -> dict[str, bool | str]:
    """Ensure every feature returned a non-empty answer."""
    response = state.get("response", "").strip()
    if not response:
        return {"ensure_passed": False, "response": "I could not complete that request."}
    return {"ensure_passed": True}


def response_formatter(state: GraphState) -> dict[str, Any]:
    """Append the assistant response to persisted conversation history."""
    greeting = state.get("greeting", "")
    response = state.get("response", "")
    if greeting and state.get("intent") != "welcome":
        response = f"{greeting} {response}"
    conversation = list(state.get("conversation", []))
    conversation.extend(
        [
            {"role": "user", "content": state.get("original_message", state.get("message", ""))},
            {
                "role": "assistant",
                "content": "Displayed the signed-in employee's profile."
                if state.get("intent") == "profile_lookup"
                else response,
            },
        ]
    )
    return {
        "conversation": conversation,
        "response": response,
        **({"awaiting_detail": ""} if not state.get("pending_action") else {}),
        **(
            {"pending_status_id": "", "pending_status_service": ""}
            if state.get("pending_action") != "request_status"
            else {}
        ),
        **(
            {"leave_conflict_ids": []}
            if state.get("intent") not in {"leave_request", "request_status"}
            else {}
        ),
    }


def out_of_scope(state: GraphState, services: RuntimeServices) -> dict[str, str]:
    """Return the configured refusal template for unsupported requests."""
    response = state.get("response", "").strip()
    if response:
        return {"response": response}
    operation = state.get("structured_operation", {})
    if operation.get("operation") == "hr.contact":
        if operation.get("needs_clarification"):
            return {"response": "Which HR topic do you need a contact for?"}
        contact = contact_reply(services, operation)
        if contact:
            prefix = (
                "I don't support that request through chat.\n\n"
                if operation.get("referral")
                else ""
            )
            return {"response": prefix + contact}
        return {"response": "I couldn't find a contact for that topic. Please contact HR."}
    return {
        "response": "I don't support that request through chat. Please contact HR for further "
        "clarification. Ask what I can do to see supported HR topics."
    }


def route_to_feature(state: GraphState, routes: dict[str, tuple[str, Any]]) -> str:
    """Select an enabled plugin by its declared intent."""
    return routes.get(state.get("intent", ""), ("out_of_scope", None))[0]


def build_main_graph(services: RuntimeServices) -> Any:
    """Discover plugins and compile the complete HR conversation graph."""
    registry = FeatureRegistry()
    path, package = feature_package_path()
    registry.discover(path, package, services)
    routes = registry.enabled_graphs(services.settings.features)
    allowed_intents = {*routes, "out_of_scope"}

    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(GraphState)
    graph.add_node("load_employee_context", lambda state: load_employee_context(state, services))
    graph.add_node("intent_router", lambda state: route_intent(state, services, allowed_intents))
    for _intent, (node_name, subgraph) in routes.items():
        graph.add_node(node_name, subgraph)
    graph.add_node("out_of_scope", lambda state: out_of_scope(state, services))
    graph.add_node("ensure_response", ensure_response)
    graph.add_node("response_formatter", response_formatter)
    graph.add_edge(START, "load_employee_context")
    graph.add_edge("load_employee_context", "intent_router")
    route_map = {intent: node_name for intent, (node_name, _) in routes.items()}
    route_map["out_of_scope"] = "out_of_scope"
    graph.add_conditional_edges(
        "intent_router",
        lambda state: route_to_feature(state, routes),
        {node_name: node_name for node_name in route_map.values()},
    )
    for node_name in set(route_map.values()):
        graph.add_edge(node_name, "ensure_response")
    graph.add_edge("ensure_response", "response_formatter")
    graph.add_edge("response_formatter", END)
    return graph.compile(checkpointer=services.checkpointer)
