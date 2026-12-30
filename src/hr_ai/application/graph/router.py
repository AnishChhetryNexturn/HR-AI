import json
import re
from collections.abc import Collection
from typing import Any

from hr_ai.application.attendance import current_attendance_time
from hr_ai.application.chat_text import (
    mentions_optional_holiday,
    requests_regularization_cancellation,
    starts_new_regularization,
    targets_another_employee,
    wants_fresh_chat,
    without_acknowledgment,
)
from hr_ai.application.features.attendance_regularization.details import (
    confirms_both_missing,
    is_follow_up,
    matches_expected_reply,
)
from hr_ai.application.features.attendance_status.absences import asks_for_absences
from hr_ai.application.features.attendance_status.loss_of_pay import asks_about_loss_of_pay
from hr_ai.application.features.leave_eligibility.graph import LEAVE_DAY_COUNT
from hr_ai.application.features.leave_request.tools import (
    looks_like_leave_follow_up,
    parse_expected_leave_reply,
)
from hr_ai.application.features.policy_qa.tools import asks_for_certification_catalog
from hr_ai.application.features.profile_update.tools import (
    PROFILE_UPDATE,
    asks_about_editable_profile_fields,
    editable_profile_fields,
    match_profile_field,
)
from hr_ai.application.graph.state import GraphState
from hr_ai.application.request_history import (
    bare_request_id,
    is_status_follow_up,
    requested_statuses,
)
from hr_ai.application.runtime import RuntimeServices
from hr_ai.application.structured_chat import OPERATIONS, interpret_request
from hr_ai.domain.services.profile_address import ADDRESS_FIELDS
from hr_ai.domain.services.reporting_leads import REPORTING_LEAD_FIELDS

_OTHER_EMPLOYEE_RESPONSE = (
    "Viewing or changing another employee's details or submitting requests on their behalf "
    "is not permitted. I can help with your own records and requests."
)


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
        "awaiting_detail": "",
        "pending_leave_message": "",
        "pending_regularization": {},
        "structured_leave_draft": {},
    }
    if targets_another_employee(message):
        return {**cleared_draft, "intent": "out_of_scope", "response": _OTHER_EMPLOYEE_RESPONSE}
    if wants_fresh_chat(message):
        return {
            **cleared_draft,
            "intent": "out_of_scope",
            "response": (
                "I've cleared the chat context and any unfinished draft. "
                "What would you like to do next?"
            ),
            "conversation": [],
            "absent_dates": [],
            "leave_conflict_ids": [],
            "last_submitted_request": {},
            "previous_request_history": "",
        }
    new_regularization = starts_new_regularization(message)
    if new_regularization:
        pending = ""
    normalized = _normalize(message)
    decision = None
    uses_structured_router = services.settings.adapters.get("llm_provider") in {
        "gemini", "ollama", "openai", "anthropic"
    }
    if (
        uses_structured_router
        and normalized not in {"cancel", "never mind"}
        and not requests_regularization_cancellation(message)
    ):
        recent_turns = state.get("conversation", [])
        limit = services.settings.conversation_history_limit
        awaiting = "" if new_regularization else state.get("awaiting_detail", "")
        decision = interpret_request(
            services,
            message,
            current_attendance_time(services).date(),
            set(allowed_intents),
            {
                "pending_workflow": pending,
                "awaiting_detail": awaiting,
                "pending_profile_field": awaiting if pending == "profile_update" else "",
                "leave_draft": state.get("structured_leave_draft", {})
                if pending == "leave_request"
                else {},
                "leave_draft_message": state.get("pending_leave_message", "")
                if pending == "leave_request"
                else "",
                "regularization_draft": state.get("pending_regularization", {})
                if pending == "attendance_regularization"
                else {},
                "last_request_service": state.get("last_submitted_request", {}).get("service"),
                "has_absent_dates": bool(state.get("absent_dates")),
                "recent_history": recent_turns[-limit:] if limit and not new_regularization else [],
            },
        )

    operation = decision.operation if decision is not None else None
    if (
        "attendance_status" in allowed_intents
        and operation in {None, "out_of_scope", "policy.answer", "attendance.absences"}
        and asks_about_loss_of_pay(message)
    ):
        return {
            **cleared_draft,
            "intent": "attendance_status",
            "structured_operation": {
                **(
                    decision.model_dump(
                        mode="json", include={"start_date", "end_date"}, exclude_none=True
                    )
                    if operation == "attendance.absences" and decision is not None
                    else {}
                ),
                "operation": "attendance.lop",
            },
        }
    if (
        "policy_qa" in allowed_intents
        and operation in {None, "out_of_scope"}
        and asks_for_certification_catalog(message)
    ):
        return {**cleared_draft, "intent": "policy_qa"}
    if (
        "request_status" in allowed_intents
        and operation in {None, "out_of_scope", "leave.history"}
        and re.search(r"\b(?:last|latest|most recent) leave request\b", normalized)
        and re.search(r"\b(?:approval|approved|status|pending|rejected)\b", normalized)
    ):
        return {**cleared_draft, "intent": "request_status"}
    if (
        "leave_eligibility" in allowed_intents
        and operation in {None, "out_of_scope", "leave.balance", "policy.answer"}
        and re.search(r"\b(?:leave|optional holidays?)\b", message, re.IGNORECASE)
        and not re.search(r"\bpolicy\b", message, re.IGNORECASE)
        and (
            re.search(r"\b(?:am i|whether i am|if i(?: am|'m))\s+eligible\b", normalized)
            or LEAVE_DAY_COUNT.search(message)
            and re.search(r"\b(?:enough|can i take|can i use)\b", message, re.IGNORECASE)
        )
    ):
        return {**cleared_draft, "intent": "leave_eligibility"}
    if decision is not None and decision.operation != "out_of_scope":
        intent = OPERATIONS[decision.operation]
        if decision.operation == "employee.other":
            return {**cleared_draft, "intent": intent, "response": _OTHER_EMPLOYEE_RESPONSE}
        fields = decision.model_dump(mode="json", exclude_none=True, exclude_unset=True)
        starts_new_leave = (
            decision.operation == "leave.apply" and fields.pop("continue_draft", None) is False
        )
        carry = (pending == intent and not starts_new_leave) or (
            pending == "leave_cancel" and decision.operation == "leave.cancel"
        )
        return {
            **({} if carry else cleared_draft),
            "intent": intent,
            "structured_operation": fields,
        }

    if (
        "leave_request" in allowed_intents
        and mentions_optional_holiday(message)
        and (
            (pending == "leave_request" and normalized == "optional holiday")
            or re.search(r"\b(?:apply|submit|book|request)\b", normalized)
            or re.match(r"(?:i (?:want|need) to )?take\b", normalized)
        )
        and not re.search(r"\b(?:cancel|withdraw|revoke)\b", normalized)
    ):
        if pending == "leave_request" and normalized == "optional holiday":
            return {"intent": "leave_request"}
        return {"intent": "leave_request", **cleared_draft}
    if (
        "holidays" in allowed_intents
        and re.search(r"\bholidays?\b", normalized)
        and not re.search(
            r"\b(?:policy|policies|apply|submit|book|cancel|withdraw|revoke)\b", normalized
        )
    ):
        return {"intent": "holidays", **cleared_draft}
    if "leave_data" in allowed_intents and re.match(
        r"how much (?:[a-z]+ ){0,4}leave\b", normalized
    ):
        return {"intent": "leave_data", **cleared_draft}
    if "profile_update" in allowed_intents:
        if asks_about_editable_profile_fields(message):
            return {"intent": "profile_update", **cleared_draft}
        profile_request = PROFILE_UPDATE.fullmatch(without_acknowledgment(message).strip())
        if profile_request and (
            match_profile_field(profile_request["field"], editable_profile_fields(services))
            or (
                (
                    re.match(
                        r"(?:(?:can|could|would) you |please )?(?:update|edit|change|set) my ",
                        _normalize(without_acknowledgment(message)),
                    )
                    or re.match(
                        r"(?:name|employee id|(?:work )?email|department|job title|"
                        r"manager(?: id)?|salary|nickname|profile)\b",
                        profile_request["field"].casefold(),
                    )
                )
                and not re.match(
                    r"(?:leave|attendance|regulari[sz]ation|check in|check out)\b",
                    profile_request["field"].casefold(),
                )
            )
        ):
            return {"intent": "profile_update", **cleared_draft}
        if pending == "profile_update" and (
            match_profile_field(message, editable_profile_fields(services))
            or (
                state.get("awaiting_detail") in REPORTING_LEAD_FIELDS
                and re.fullmatch(r"[\w@.'+ -]{1,254}", message.strip())
            )
            or (
                state.get("awaiting_detail") in ADDRESS_FIELDS
                and re.match(r"^address line 1\s*:", message.strip(), re.IGNORECASE)
            )
            or normalized in {"cancel", "never mind"}
            or re.match(r"^(?:to|as|is)\s+", message, re.IGNORECASE)
            or (
                state.get("awaiting_detail") in {"phone", "work_phone"}
                and re.fullmatch(r"[+\d(). -]+", message.strip())
            )
            or (
                state.get("awaiting_detail") == "personal_email"
                and re.fullmatch(r"\S+@\S+", message.strip())
            )
        ):
            return {"intent": "profile_update"}
    if requests_regularization_cancellation(message):
        return {
            **cleared_draft,
            "intent": "out_of_scope",
            "response": (
                "Cancelling a submitted regularization request isn't supported through this "
                "assistant. Open the request in Zoho People to check your cancellation options."
            ),
        }
    typed_id = bare_request_id(message)
    if (
        "request_status" in allowed_intents
        and typed_id
        and (
            pending == "request_status"
            or typed_id in state.get("leave_conflict_ids", [])
            or typed_id == state.get("last_submitted_request", {}).get("id")
        )
    ):
        return (
            {"intent": "request_status"}
            if pending == "request_status"
            else {"intent": "request_status", **cleared_draft}
        )
    if (
        "request_status" in allowed_intents
        and re.search(r"\b(?:approval|status|has .+ been approved|is .+ approved)\b", normalized)
        and re.search(
            r"\b(?:(?:this|that|the last|my last) request|request (?:id )?\d+|"
            r"(?:this|that|it) (?:been )?approved)\b",
            normalized,
        )
    ):
        return {"intent": "request_status", **cleared_draft}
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
    if requested_statuses(message) and (
        re.search(r"\b(?:show|list|view|check|see|find|requests?)\b", normalized)
        and not re.search(r"\b(?:apply|submit|create|file|cancel)\b", normalized)
    ):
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
        and state.get("awaiting_detail", "") in {"", "punch_reason"}
        and confirms_both_missing(message)
    ):
        return {"intent": pending}
    awaiting = "" if new_regularization else state.get("awaiting_detail", "")
    if (
        pending == "request_status"
        and "request_status" in allowed_intents
        and (
            normalized
            in {
                "leave",
                "leave request",
                "regularization",
                "regularisation",
                "attendance regularization",
            }
        )
    ):
        return {"intent": "request_status"}
    if (
        pending == "attendance_regularization"
        and pending in allowed_intents
        and (
            awaiting in {"batch_times_mode", "batch_punch_details"}
            or matches_expected_reply(message, awaiting)
            or normalized in {"cancel", "never mind"}
        )
    ):
        return {"intent": pending}
    if pending == "leave_request" and pending in allowed_intents:
        reply = parse_expected_leave_reply(message, awaiting, services)
        if reply:
            if state.get("structured_leave_draft"):
                return {
                    "intent": pending,
                    "structured_operation": {"operation": "leave.apply", **reply},
                }
            leave_type = reply.get("leave_type")
            session = reply.get("session")
            if isinstance(leave_type, str):
                return {"intent": pending, "message": leave_type.replace("_", " ")}
            if isinstance(session, str):
                return {"intent": pending, "message": session.replace("_", " ")}
            return {"intent": pending}

    refers_to_absences = (
        re.search(r"\b(?:regulari[sz]e|regulari[sz]ation)\b", normalized)
        and re.search(r"\b(?:those|these|that|this) (?:absent )?(?:days?|dates?)\b", normalized)
        and not re.search(r"\b(?:how many|which|show|list|check)\b", normalized)
    )
    follows_absence_lookup = state.get("previous_operation") in {
        "attendance.absences",
        "regularization.from_absences",
    } and re.fullmatch(
        r"(?:(?:can|could|would) you |please )?(?:apply|raise|prepare|start) "
        r"(?:(?:for|a|my) )?regulari[sz]ation(?: requests?)?",
        normalized,
    )
    if "attendance_regularization" in allowed_intents and (
        refers_to_absences or follows_absence_lookup
    ):
        if not state.get("absent_dates"):
            return {
                **cleared_draft,
                "intent": "out_of_scope",
                "response": (
                    "I don't have absent dates to prefill. Ask me to check your absences "
                    "for a week, month, or date range first."
                ),
            }
        return {
            **cleared_draft,
            "intent": "attendance_regularization",
            "structured_operation": {"operation": "regularization.from_absences"},
        }

    direct_match = _match_direct_example(message, all_intents)
    if "attendance_status" in allowed_intents and asks_for_absences(message):
        return {
            **cleared_draft,
            "intent": "attendance_status",
            "structured_operation": {"operation": "attendance.absences"},
        }

    if new_regularization and "attendance_regularization" in allowed_intents:
        return {"intent": "attendance_regularization", **cleared_draft}

    if (
        pending == "attendance_regularization"
        and pending in allowed_intents
        and not awaiting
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
        if state.get("pending_action") == "leave_cancel" and (
            not uses_structured_router
            or _looks_like_leave_cancel_follow_up(message)
            or looks_like_leave_follow_up(message, services)
            or bare_request_id(message)
            or normalized in {"cancel", "never mind"}
        ):
            return {"intent": "leave_request"}
        if state.get("pending_action") == "leave_request" and looks_like_leave_follow_up(
            state["message"], services
        ):
            return {"intent": "leave_request"}
    if uses_structured_router:
        if decision is not None:
            return {**cleared_draft, "intent": "out_of_scope"}
        return {
            "intent": "out_of_scope",
            "response": (
                "I couldn't tell which HR task you want. Could you rephrase what you'd like me "
                "to do?"
            ),
        }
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
    raw_intent = services.llm.generate("router", prompt).strip()
    try:
        legacy_decision = json.loads(raw_intent)
    except json.JSONDecodeError:
        legacy_decision = raw_intent  # Support existing providers that return a plain intent.
    legacy_intent = (
        legacy_decision.get("intent") if isinstance(legacy_decision, dict) else legacy_decision
    )
    if legacy_intent == "other_employee":
        return {**cleared_draft, "intent": "out_of_scope", "response": _OTHER_EMPLOYEE_RESPONSE}
    resolved_intent = (
        legacy_intent
        if isinstance(legacy_intent, str) and legacy_intent in allowed_intents
        else "out_of_scope"
    )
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
    normalized_message = _normalize(without_acknowledgment(message))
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
