from types import SimpleNamespace
from unittest.mock import Mock

from langgraph.types import Interrupt

from hr_ai.interfaces.api import routes_auth
from hr_ai.interfaces.api import routes_salesforce_chat as salesforce
from hr_ai.interfaces.api.schemas import ChatResponse


def test_shared_callback_dispatches_salesforce_state(monkeypatch) -> None:
    handler = Mock()
    monkeypatch.setattr(routes_auth, "salesforce_zoho_callback", handler)
    request = SimpleNamespace(cookies={"hr_ai_salesforce_state": "salesforce-state"})
    routes_auth.callback(request, code="code", state="salesforce-state")
    handler.assert_called_once_with(
        request, start=None, state="salesforce-state", code="code"
    )


def test_salesforce_confirmation_only_resumes_a_displayed_preview(monkeypatch) -> None:
    interrupt = Interrupt(
        value={
            "kind": "regularization_preview_confirmation",
            "expected": {
                "worked_date": "2025-12-14",
                "check_in": "09:00:00",
                "check_out": "18:00:00",
                "reason": "Forgot to check-in",
            },
        }
    )
    task = SimpleNamespace(id="pending-preview", interrupts=[interrupt])
    state = SimpleNamespace(values={"employee_id": "E1001"}, tasks=[task])
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(graph=SimpleNamespace(get_state=lambda _: state)))
    )
    run = Mock(return_value=ChatResponse(thread_id="thread", response="Successfully submitted."))
    monkeypatch.setattr(salesforce, "run_chat", run)
    body = salesforce.SalesforceChatRequest(employeeId="E1001", sessionId="sf", message="Yes")
    draft = {}

    preview, _ = salesforce._run_turn(request, body, "thread", draft)
    assert preview.action == "confirm"
    assert "09:00" in preview.answer
    run.assert_not_called()

    result, _ = salesforce._run_turn(request, body, "thread", draft)
    assert result.answer == "Successfully submitted."
    assert run.call_args.args[0].resume_payload["expected"] == interrupt.value["expected"]
    assert not draft
