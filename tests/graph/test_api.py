from fastapi.testclient import TestClient

from hr_ai.container import build_container
from hr_ai.interfaces.api.main import create_app


def test_chat_endpoint_and_interrupt_resume() -> None:
    container = build_container()
    client = TestClient(create_app(container))
    assert client.get("/health").json() == {"status": "ok"}

    response = client.post(
        "/chat",
        json={"thread_id": "api-profile-test", "message": "update phone to +1-555-0155"},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["interrupts"][0]["kind"] == "profile_update_confirmation"
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-555-0101"

    resumed = client.post(
        "/chat",
        json={"thread_id": "api-profile-test", "resume_payload": {"approved": True}},
    )
    assert resumed.status_code == 200
    assert "Profile updated" in resumed.json()["response"]
    assert container.employee_repo.get_employee("E1001").attributes["phone"] == "+1-555-0155"


def test_chat_refuses_to_resume_another_employees_thread() -> None:
    container = build_container()
    client = TestClient(create_app(container))
    client.post("/chat", json={"thread_id": "owned-thread", "message": "hello"})
    container.auth.employee_id = "E1002"
    response = client.post(
        "/chat",
        json={"thread_id": "owned-thread", "resume_payload": True},
    )
    assert response.status_code == 403
