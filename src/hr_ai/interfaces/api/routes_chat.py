from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langgraph.types import Command

from hr_ai.interfaces.api.deps import authenticate_employee, get_container
from hr_ai.interfaces.api.schemas import ChatRequest, ChatResponse

router = APIRouter()
bearer = HTTPBearer(auto_error=False)


@router.post("/chat", response_model=ChatResponse)
def chat(
    body: ChatRequest,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> ChatResponse:
    """Run or resume a graph invocation for the authenticated employee."""
    container = get_container(request)
    employee_id = authenticate_employee(container, credentials, request)
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": body.thread_id}}
    snapshot = graph.get_state(config)
    thread_owner = snapshot.values.get("employee_id")
    if thread_owner is not None and thread_owner != employee_id:
        raise HTTPException(status_code=403, detail="This conversation belongs to another employee")
    if body.resume_payload is not None:
        result: dict[str, Any] = graph.invoke(Command(resume=body.resume_payload), config)
    else:
        if not body.message:
            raise HTTPException(status_code=422, detail="A message is required to start a turn")
        result = graph.invoke(
            {"employee_id": employee_id, "message": body.message},
            config,
        )
    snapshot = graph.get_state(config)
    interrupts = [item.value for task in snapshot.tasks for item in task.interrupts]
    return ChatResponse(
        thread_id=body.thread_id,
        intent=result.get("intent"),
        response=result.get("response"),
        citations=result.get("citations", []),
        interrupts=interrupts,
    )
