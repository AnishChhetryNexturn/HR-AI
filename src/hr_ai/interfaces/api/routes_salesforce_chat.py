"""Salesforce conversation adapter for the existing NexHR graph."""

import re
import secrets
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, ValidationError

from hr_ai.application.attendance import current_attendance_time
from hr_ai.application.attendance_regularization import prepare_range
from hr_ai.application.features.attendance_regularization.details import (
    collect_details,
    collect_single_day_punches,
)
from hr_ai.domain.entities.regularization import MissingPunch, RegularizationRange
from hr_ai.domain.errors import ConflictError, NotFoundError
from hr_ai.infrastructure.auth.zoho_people_oauth import ZohoPeopleOAuthAuthenticator
from hr_ai.interfaces.api.deps import get_container
from hr_ai.interfaces.api.routes_chat import _owned_chat_snapshot, run_chat
from hr_ai.interfaces.api.schemas import ChatRequest

router = APIRouter()
_FORM_HINT = (
    "Send one worked date per line in this format: YYYY-MM-DD, 09:00, 18:00, "
    "Forgot to check-in. Use 'Forgot to check-in' or 'Forgot to check-out' as the reason. "
    "Send all requested dates, or reply No to cancel."
)
_CONFIRMATIONS = {
    "leave_request_confirmation",
    "leave_cancel_confirmation",
    "profile_update_confirmation",
    "policy_sync_confirmation",
    "regularization_preview_confirmation",
}


class SalesforceChatRequest(BaseModel):
    employeeId: str = Field(min_length=1, max_length=128)
    sessionId: str = Field(min_length=1, max_length=256)
    message: str = Field(min_length=1, max_length=12000)


class SalesforceChatResponse(BaseModel):
    answer: str
    sessionId: str
    needsHuman: bool
    action: Literal["collect_details", "confirm", "link_zoho"] | None = None
    linkUrl: str | None = None


def _integration(request: Request):
    container = get_container(request)
    callback = str(container.settings.zoho.get("redirect_uri", ""))
    key = str(container.settings.zoho.get("salesforce_api_key", ""))
    url = urlsplit(callback)
    local_loopback = (
        container.settings.environment == "local"
        and url.scheme == "http"
        and url.hostname == "127.0.0.1"
        and request.url.hostname == "127.0.0.1"
        and request.client is not None
        and request.client.host == "127.0.0.1"
    )
    oauth = container.oauth_login
    if (
        not key
        or (url.scheme != "https" and not local_loopback)
        or not url.hostname
        or url.query
        or url.fragment
        or url.path not in {"/auth/zoho/callback", "/auth/callback"}
        or container.settings.database.get("mode") != "postgres"
        or not isinstance(oauth, ZohoPeopleOAuthAuthenticator)
    ):
        raise HTTPException(503, "Salesforce chat integration is unavailable.")
    return container.settings.database["url"], callback, key, oauth


@router.post("/api/v1/chat", response_model=SalesforceChatResponse)
def salesforce_chat(body: SalesforceChatRequest, request: Request) -> SalesforceChatResponse:
    database, callback, key, oauth = _integration(request)
    supplied = request.headers.get("Authorization", "").encode()
    if not secrets.compare_digest(supplied, f"Bearer {key}".encode()):
        raise HTTPException(401, "Valid Salesforce integration credentials are required.")
    turn_key = request.headers.get("Idempotency-Key", "").strip()
    if not turn_key or len(turn_key) > 256 or not body.message.strip():
        raise HTTPException(422, "Provide a message and an Idempotency-Key (up to 256 characters).")

    with psycopg.connect(database) as connection:
        connection.execute(
            "INSERT INTO salesforce_chat_sessions (session_id, employee_id, thread_id) "
            "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (body.sessionId, body.employeeId, f"salesforce:{uuid4()}"),
        )
        connection.commit()
        owner, thread, draft = connection.execute(
            "SELECT employee_id, thread_id, draft FROM salesforce_chat_sessions "
            "WHERE session_id = %s FOR UPDATE",
            (body.sessionId,),
        ).fetchone()
        if owner != body.employeeId:
            raise HTTPException(403, "This conversation belongs to another employee.")
        try:
            oauth.get_access_token(owner)
        except PermissionError:
            state = secrets.token_urlsafe(32)
            connection.execute("DELETE FROM salesforce_zoho_links WHERE expires_at <= now()")
            connection.execute(
                "INSERT INTO salesforce_zoho_links VALUES (%s, %s, now() + interval '10 minutes')",
                (state, owner),
            )
            return SalesforceChatResponse(
                answer="Connect your Zoho People account to continue.",
                sessionId=body.sessionId,
                needsHuman=True,
                action="link_zoho",
                linkUrl=f"{callback}?start={state}",
            )

        # Commit the turn reservation before calling a workflow that may write to Zoho.
        with psycopg.connect(database) as turns:
            previous = turns.execute(
                "SELECT message, response FROM salesforce_chat_turns "
                "WHERE session_id = %s AND turn_key = %s",
                (body.sessionId, turn_key),
            ).fetchone()
            if previous is not None:
                if previous[0] != body.message or previous[1] is None:
                    raise HTTPException(409, "This turn key is used or its outcome is unknown.")
                return SalesforceChatResponse.model_validate(previous[1])
            turns.execute(
                "INSERT INTO salesforce_chat_turns (session_id, turn_key, message) "
                "VALUES (%s, %s, %s)",
                (body.sessionId, turn_key, body.message),
            )
        response, thread = _run_turn(request, body, thread, draft)
        connection.execute(
            "UPDATE salesforce_chat_sessions SET thread_id = %s, draft = %s WHERE session_id = %s",
            (thread, Jsonb(draft), body.sessionId),
        )
        connection.execute(
            "UPDATE salesforce_chat_turns SET response = %s "
            "WHERE session_id = %s AND turn_key = %s",
            (Jsonb(response.model_dump()), body.sessionId, turn_key),
        )
        return response


def salesforce_zoho_callback(
    request: Request,
    start: str | None = None,
    state: str | None = None,
    code: str | None = None,
):
    database, callback, _, oauth = _integration(request)
    if start and not state and not code:
        with psycopg.connect(database) as connection:
            exists = connection.execute(
                "SELECT 1 FROM salesforce_zoho_links WHERE state = %s AND expires_at > now()",
                (start,),
            ).fetchone()
        if exists:
            response = RedirectResponse(oauth.authorization_url(start, callback), status_code=303)
            response.set_cookie(
                "hr_ai_salesforce_state",
                start,
                max_age=600,
                httponly=True,
                secure=urlsplit(callback).scheme == "https",
                samesite="lax",
                path="/auth",
            )
            return response
    cookie = request.cookies.get("hr_ai_salesforce_state", "")
    if not state or not code or not secrets.compare_digest(state.encode(), cookie.encode()):
        raise HTTPException(400, "The authorization link is invalid or expired.")
    with psycopg.connect(database) as connection:
        row = connection.execute(
            "DELETE FROM salesforce_zoho_links WHERE state = %s AND expires_at > now() "
            "RETURNING employee_id",
            (state,),
        ).fetchone()
    if row is None:
        raise HTTPException(400, "The authorization link is invalid or expired.")
    try:
        oauth.complete_verified_login(code, callback, expected_employee=row[0])
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    response = HTMLResponse(
        Path(__file__).with_name("web").joinpath("zoho-connected.html").read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    response.delete_cookie("hr_ai_salesforce_state", path="/auth")
    return response


def _preview(item: dict) -> str:
    kind = item.get("kind")
    if kind in {"leave_request_confirmation", "leave_cancel_confirmation"}:
        verb = "Cancel" if kind == "leave_cancel_confirmation" else "Request"
        summary = (
            f"{verb} {item['leave_type']} from {item['start_date']} to {item['end_date']}. "
            f"Total: {item['requested_days']} day(s)."
        )
        return "\n".join(
            [summary]
            + [
                f"{day['leave_date']}: {day['duration'].replace('_', ' ')}"
                + (f" ({day['session'].replace('_', ' ')})" if day.get("session") else "")
                for day in item.get("days", [])
            ]
        )
    if kind == "profile_update_confirmation":
        labels = item.get("labels", {})
        return "Update profile. " + ", ".join(
            f"{labels.get(field, field)}: {value}" for field, value in item["changes"].items()
        )
    if kind == "policy_sync_confirmation":
        return "Import policy files: " + ", ".join(item["documents"])
    corrections = item["expected"]
    if isinstance(corrections, dict):
        corrections = [corrections]
    return "Review attendance corrections:\n" + "\n".join(
        f"{row['worked_date']}: {row['check_in']} to {row['check_out']}, {row['reason']}"
        for row in corrections
    )


def _regularization_draft(
    request: Request, owner: str, message: str, item: dict, draft: dict
) -> dict:
    container = get_container(request)
    now = current_attendance_time(container)
    allowed = item.get("absent_dates") or []
    form_date = item.get("draft", {}).get("worked_date")
    punches = []
    if "," in message:
        for line in message.splitlines():
            worked_date, check_in, check_out, reason = (
                part.strip() for part in line.split(",", maxsplit=3)
            )
            punches.append(
                MissingPunch(
                    worked_date=worked_date,
                    missing_time=check_in,
                    check_out_time=check_out,
                    reason=reason,
                )
            )
    else:
        details = draft.setdefault("details", {})
        supplied = collect_details(message, {}, now.date())
        details.update(
            {field: supplied[field] for field in ("reason", "worked_date") if field in supplied}
        )
        shared = re.search(r"\b(?:both|all)\s+(?:requested\s+)?days\b", message, re.I)
        time_range = re.search(
            r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s+(?:to|until)\s+"
            r"(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b",
            message,
            re.I,
        )
        labelled = message
        if time_range:
            labelled = f"check in at {time_range[1]} and check out at {time_range[2]}"
        times = collect_single_day_punches(labelled, {}, now.date()) or {}
        details.update(
            {field: times[field] for field in ("time", "check_out_time") if field in times}
        )
        if shared:
            details["shared_times"] = True
        dates = allowed or [form_date or details.get("worked_date")]
        missing = []
        if not all(dates):
            missing.append("the worked date")
        if not details.get("time") or not details.get("check_out_time"):
            missing.append("both check-in and check-out times with AM/PM or in 24-hour format")
        if not details.get("reason"):
            missing.append("the reason (Forgot to check-in or Forgot to check-out)")
        if len(dates) > 1 and not details.get("shared_times"):
            missing.append("whether the times apply to all requested dates")
        if missing:
            return {"missing": "Please provide " + "; ".join(missing) + "."}
        punches.extend(
            MissingPunch(
                worked_date=day,
                missing_time=details["time"],
                check_out_time=details["check_out_time"],
                reason=details["reason"],
            )
            for day in dates
        )
    dates = [punch.worked_date for punch in punches]
    if allowed and any(day.isoformat() not in allowed for day in dates):
        raise ValueError("Choose only dates from your request.")
    if len(set(dates)) != len(dates):
        raise ValueError("Enter each worked date once.")
    window = RegularizationRange(period="Custom", start_date=min(dates), end_date=max(dates))
    expected = prepare_range(container.attendance_repo, owner, window, punches, now)
    return {
        "window": window.model_dump(mode="json"),
        "punches": [punch.model_dump(mode="json") for punch in punches],
        "expected": [row.model_dump(mode="json") for row in expected],
    }


def _run_turn(
    request: Request, body: SalesforceChatRequest, thread: str, draft: dict
) -> tuple[SalesforceChatResponse, str]:
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": thread}}
    snapshot = _owned_chat_snapshot(graph, config, body.employeeId)
    pending = [(task.id, item.value) for task in snapshot.tasks for item in task.interrupts]
    if len(pending) > 1:
        raise HTTPException(409, "This conversation has multiple pending actions.")

    def reply(answer: str, action=None):
        return SalesforceChatResponse(
            answer=answer,
            action=action,
            needsHuman=action is not None,
            sessionId=body.sessionId,
        ), thread

    chat_input = ChatRequest(thread_id=thread, message=body.message)
    if pending:
        interrupt_id, item = pending[0]
        kind = item.get("kind")
        # Drafts and displayed previews are valid only for this particular interrupt.
        if draft.get("interrupt_id") != interrupt_id:
            draft.clear()
        decision = body.message.strip().casefold().rstrip(".!?")
        payload = None
        if decision == "no":
            payload = {"approved": False}
        elif kind == "regularization_confirmation":
            if decision == "yes" and draft.get("correction"):
                payload = {"approved": True, "confirmed": True, **draft["correction"]}
            else:
                draft.pop("correction", None)
                draft["interrupt_id"] = interrupt_id
                try:
                    correction = _regularization_draft(
                        request, body.employeeId, body.message, item, draft
                    )
                except (ValueError, KeyError, ValidationError, ConflictError, NotFoundError):
                    return reply(_FORM_HINT, "collect_details")
                if correction.get("missing"):
                    return reply(correction["missing"], "collect_details")
                draft.update(interrupt_id=interrupt_id, correction=correction)
                return reply(
                    _preview(correction) + "\nReply Yes to submit or No to cancel.", "confirm"
                )
        elif kind in _CONFIRMATIONS:
            if kind == "leave_cancel_confirmation" and not draft.get("reason"):
                if decision not in {"yes", "no"} and body.message.strip():
                    draft.update(interrupt_id=interrupt_id, reason=body.message.strip())
                    return reply(
                        _preview(item) + f" Reason: {draft['reason']}. Reply Yes or No.", "confirm"
                    )
                return reply("What is the reason for cancelling this leave?", "collect_details")
            if decision == "yes" and draft.get("interrupt_id") == interrupt_id:
                payload = {
                    "approved": True,
                    "confirmed": True,
                    "expected": item.get("expected"),
                    "expected_days": item.get("days"),
                    "reason": draft.get("reason"),
                }
            else:
                draft["interrupt_id"] = interrupt_id
                return reply(_preview(item) + "\nReply Yes to proceed or No to cancel.", "confirm")
        else:
            return reply("Reply No to dismiss this pending request.")
        draft.clear()
        chat_input = ChatRequest(thread_id=thread, resume_payload=payload)

    result = run_chat(chat_input, request, body.employeeId)
    if result.thread_id != thread:
        return reply(result.response or "Conversation reset.")[0], f"salesforce:{uuid4()}"
    if result.interrupts:
        item = result.interrupts[0]
        kind = item.get("kind")
        if kind == "regularization_confirmation":
            dates = item.get("absent_dates") or []
            prompt = f"Requested dates: {', '.join(dates)}. " if dates else ""
            return reply(prompt + _FORM_HINT, "collect_details")
        if kind == "leave_cancel_confirmation":
            return reply(_preview(item) + " What is the cancellation reason?", "collect_details")
        if kind in _CONFIRMATIONS:
            draft["interrupt_id"] = next(
                task.id for task in graph.get_state(config).tasks if task.interrupts
            )
            return reply(_preview(item) + "\nReply Yes to proceed or No to cancel.", "confirm")
        return reply("Reply No to dismiss this pending request.")
    state = graph.get_state(config).values
    action = "collect_details" if state.get("awaiting_detail") else None
    return reply(result.response or "What would you like to do next?", action)
