from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from hr_ai.application.policy_documents import PolicyDocumentSyncService
from hr_ai.interfaces.api.deps import authenticate_employee, get_container

router = APIRouter(prefix="/policies", tags=["Policies"])
bearer = HTTPBearer(auto_error=False)


class PolicySyncRequest(BaseModel):
    confirmed: bool = False
    document_ids: list[str] | None = None


@router.get("/documents")
def list_policy_documents(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> list[dict[str, str | bool]]:
    container = get_container(request)
    employee_id = authenticate_employee(container, credentials, request)
    documents = PolicyDocumentSyncService(container).list_documents(employee_id)
    imported = container.employee_policy_store.imported_document_ids(employee_id)
    return [
        {
            "document_id": document.document_id,
            "name": document.name,
            "source": document.source,
            "updated_at": document.updated_at.isoformat(),
            "supported": document.supported,
            "category": document.category or "",
            "importable": document.importable,
            "imported": document.importable and document.document_id in imported,
        }
        for document in documents
    ]


@router.post("/sync")
def sync_policy_documents(
    body: PolicySyncRequest,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> dict[str, object]:
    if body.confirmed is not True:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required")
    container = get_container(request)
    employee_id = authenticate_employee(container, credentials, request)
    service = PolicyDocumentSyncService(container)
    try:
        documents = service.sync(employee_id, body.document_ids)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "synchronized": len(documents),
        "documents": [document.name for document in documents],
    }
