from dataclasses import asdict, dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Annotated
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, StrictBool
from python_calamine import CalamineError

from hr_ai.application.hr_contacts import load_contacts, validate_contact_workbook
from hr_ai.infrastructure.hr_contacts_workbook import replace_contact_workbook
from hr_ai.interfaces.api.deps import authenticate_employee, get_container

_MAX_UPLOAD = 5 * 1024 * 1024
_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_PREVIEW_TTL = 900
_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Preview:
    token: str
    content: bytes
    original: str | None
    expires: float
    count: int


class Confirmation(BaseModel):
    preview_id: str
    confirmed: StrictBool


def _authorized(request: Request, credentials: HTTPAuthorizationCredentials | None) -> str:
    container = get_container(request)
    if container.oauth_login is None:
        raise HTTPException(403, "Zoho sign-in is required for HR contacts administration.")
    employee = authenticate_employee(container, credentials, request)
    allowed = {
        entry.strip()
        for entry in container.settings.hr_contacts_admin_employee_ids.split(",")
        if entry.strip()
    }
    if employee not in allowed:
        raise HTTPException(403, "You do not have access to HR contacts administration.")
    return employee


def _fingerprint(path: Path) -> str | None:
    try:
        return sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def build_hr_contacts_admin_router() -> APIRouter:
    router = APIRouter(tags=["HR contacts administration"])
    previews: dict[str, Preview] = {}
    lock = Lock()

    @router.get("/hr-contacts-admin.html", include_in_schema=False)
    def admin_page(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> RedirectResponse:
        _authorized(request, credentials)
        return RedirectResponse("/#hr-contacts", headers={"Cache-Control": "no-store"})

    @router.get("/admin/hr-contacts/access")
    def access(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> dict[str, bool]:
        _authorized(request, credentials)
        return {"allowed": True}

    @router.get("/admin/hr-contacts/current")
    def current(
        request: Request,
        response: Response,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> dict[str, list[dict[str, str]]]:
        _authorized(request, credentials)
        response.headers["Cache-Control"] = "no-store"
        contacts = load_contacts(get_container(request))
        return {"contacts": [asdict(contact) for contact in contacts.values()]}

    @router.post("/admin/hr-contacts/preview")
    async def preview(
        request: Request,
        response: Response,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> dict[str, object]:
        employee = _authorized(request, credentials)
        response.headers["Cache-Control"] = "no-store"
        if request.headers.get("content-type", "").split(";", 1)[0] != _CONTENT_TYPE:
            raise HTTPException(415, "Choose an .xlsx workbook.")
        received = bytearray()
        async for chunk in request.stream():
            if len(received) + len(chunk) > _MAX_UPLOAD:
                raise HTTPException(413, "The workbook must be 5 MB or smaller.")
            received.extend(chunk)
        content = bytes(received)
        try:
            with ZipFile(BytesIO(content)) as archive:
                names = archive.namelist()
                if "xl/workbook.xml" not in names or "xl/vbaProject.bin" in names:
                    raise ValueError("Choose an Excel .xlsx workbook without macros.")
                if sum(item.file_size for item in archive.infolist()) > 50 * 1024 * 1024:
                    raise ValueError("The workbook expands beyond the supported size.")
            contacts = validate_contact_workbook(content)
        except (CalamineError, BadZipFile) as exc:
            raise HTTPException(422, "The workbook could not be read.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

        path = Path(get_container(request).settings.hr_contacts_workbook)
        with lock:
            now = monotonic()
            for key in [key for key, item in previews.items() if item.expires <= now]:
                del previews[key]
            staged = Preview(
                uuid4().hex, content, _fingerprint(path), now + _PREVIEW_TTL, len(contacts)
            )
            previews[employee] = staged
        return {
            "preview_id": staged.token,
            "contacts": [asdict(item) for item in contacts.values()],
        }

    @router.post("/admin/hr-contacts/confirm")
    def confirm(
        body: Confirmation,
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> dict[str, int]:
        employee = _authorized(request, credentials)
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            raise HTTPException(415, "Send the confirmation as JSON.")
        if not body.confirmed:
            raise HTTPException(422, "Explicit confirmation is required.")
        path = Path(get_container(request).settings.hr_contacts_workbook)
        with lock:
            staged = previews.get(employee)
            if not staged or staged.token != body.preview_id or staged.expires <= monotonic():
                raise HTTPException(409, "This preview is unavailable. Upload the workbook again.")
            if staged.original != _fingerprint(path):
                del previews[employee]
                raise HTTPException(409, "The live workbook changed. Preview your upload again.")
            try:
                replace_contact_workbook(path, staged.content)
            except OSError as exc:
                raise HTTPException(503, "The live workbook could not be replaced.") from exc
            del previews[employee]
        return {"contacts": staged.count}

    return router
