from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langgraph.types import Command

from hr_ai.application.chat_text import starts_new_regularization, wants_fresh_chat
from hr_ai.application.features.welcome.tools import welcome_attendance, welcome_message
from hr_ai.infrastructure.observability.timing import timed_stage
from hr_ai.interfaces.api.deps import authenticate_employee, get_container
from hr_ai.interfaces.api.schemas import ChatRequest, ChatResponse, ChatThread

router = APIRouter()
bearer = HTTPBearer(auto_error=False)


def _owned_chat_snapshot(graph: Any, config: dict[str, Any], employee_id: str) -> Any:
    snapshot = graph.get_state(config)
    thread_owner = snapshot.values.get("employee_id")
    if thread_owner is not None and thread_owner != employee_id:
        raise HTTPException(status_code=403, detail="This conversation belongs to another employee")
    return snapshot


@router.post("/chat/restart", response_model=ChatThread)
def restart_chat(
    body: ChatThread,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> ChatThread:
    container = get_container(request)
    employee_id = authenticate_employee(container, credentials, request)
    config = {"configurable": {"thread_id": body.thread_id}}
    snapshot = _owned_chat_snapshot(request.app.state.graph, config, employee_id)
    if snapshot.values.get("employee_id") == employee_id:
        container.checkpointer.delete_thread(body.thread_id)
    return ChatThread(thread_id=str(uuid4()))


@router.get("/chat/welcome")
def chat_welcome(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> dict[str, str | dict[str, str] | None]:
    """Show the personalized welcome without adding a conversation turn."""
    container = get_container(request)
    employee_id = authenticate_employee(container, credentials, request)
    employee = container.employee_repo.get_employee(employee_id)
    return {
        "response": welcome_message(container, employee.name),
        "attendance": welcome_attendance(container, employee_id),
    }


@router.post("/chat", response_model=ChatResponse)
def chat(
    body: ChatRequest,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> ChatResponse:
    """Run or resume a graph invocation for the authenticated employee."""
    container = get_container(request)
    with timed_stage("chat.authentication"):
        employee_id = authenticate_employee(container, credentials, request)
    return run_chat(body, request, employee_id)


def run_chat(body: ChatRequest, request: Request, employee_id: str) -> ChatResponse:
    container = get_container(request)
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": body.thread_id}}
    with timed_stage("chat.checkpoint.read_before"):
        snapshot = _owned_chat_snapshot(graph, config, employee_id)
    if body.resume_payload is None and body.message and wants_fresh_chat(body.message):
        if snapshot.values.get("employee_id") == employee_id:
            container.checkpointer.delete_thread(body.thread_id)
        return ChatResponse(
            thread_id=str(uuid4()),
            response="I've deleted this conversation. What would you like to do next?",
        )
    pending = [item.value for task in snapshot.tasks for item in task.interrupts]
    if body.resume_payload is not None:
        if body.message:
            raise HTTPException(
                status_code=422, detail="Send a message or a confirmation separately."
            )
        if not pending:
            raise HTTPException(status_code=409, detail="There is no pending confirmation.")
        payload = body.resume_payload
        approved = payload is True or (
            isinstance(payload, dict) and payload.get("approved") is True
        )
        if approved and any(
            isinstance(item, dict) and item.get("kind") == "leave_cancel_confirmation"
            for item in pending
        ):
            reason = payload.get("reason") if isinstance(payload, dict) else None
            if not isinstance(reason, str) or not reason.strip():
                raise HTTPException(status_code=422, detail="Reason for cancellation is required.")
        with timed_stage("chat.workflow.resume"):
            result: dict[str, Any] = graph.invoke(Command(resume=payload), config)
    else:
        if not body.message:
            raise HTTPException(status_code=422, detail="A message is required to start a turn")
        if pending:
            replace_preview = starts_new_regularization(body.message) and all(
                isinstance(item, dict)
                and item.get("kind")
                in {"regularization_confirmation", "regularization_preview_confirmation"}
                for item in pending
            )
            if replace_preview:
                with timed_stage("chat.workflow.dismiss_previous"):
                    graph.invoke(Command(resume={"approved": False}), config)
            else:
                return ChatResponse(
                    thread_id=body.thread_id,
                    response="Review the pending preview and choose Confirm or Cancel to continue.",
                    interrupts=pending,
                )
        with timed_stage("chat.workflow.run"):
            result = graph.invoke(
                {"employee_id": employee_id, "message": body.message},
                config,
            )
    with timed_stage("chat.checkpoint.read_after"):
        snapshot = graph.get_state(config)
    interrupts = [item.value for task in snapshot.tasks for item in task.interrupts]
    response = result.get("response")
    greeting = result.get("greeting", "")
    if body.resume_payload is None and interrupts:
        intro = next(
            (item["intro"] for item in interrupts if isinstance(item, dict) and item.get("intro")),
            "",
        )
        response = " ".join(part for part in (greeting, intro) if part) or response
    elif greeting and body.resume_payload is not None and response:
        response = response.removeprefix(f"{greeting} ")
    return ChatResponse(
        thread_id=body.thread_id,
        intent=result.get("intent"),
        response=response,
        citations=result.get("citations", []),
        interrupts=interrupts,
    )
