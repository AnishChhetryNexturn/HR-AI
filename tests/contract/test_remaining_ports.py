from pathlib import Path

from hr_ai.container import build_container
from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.infrastructure.auth.mock_auth import MockAuthenticator
from hr_ai.infrastructure.auth.mock_oauth_login import MockOAuthLogin
from hr_ai.infrastructure.llm.fake_llm import FakeLLM
from hr_ai.infrastructure.persistence.memory_auditor import MemoryAuditor
from hr_ai.infrastructure.retrieval.in_memory.retriever import InMemoryPolicyRetriever
from hr_ai.settings import Settings

ROOT = Path(__file__).parents[2]


def test_auth_llm_auditor_and_retriever_mock_contracts() -> None:
    assert MockAuthenticator("E1001").authenticate(None) == "E1001"
    oauth = MockOAuthLogin()
    _, state = oauth.begin_login()
    session = oauth.complete_login("test-code", state)
    oauth.logout(session)
    assert FakeLLM({"router": "policy_qa"}).generate("router", "ignored") == "policy_qa"

    auditor = MemoryAuditor()
    auditor.record(AuditEvent(employee_id="E1001", action="contract-test"))
    assert len(auditor.events) == 1

    retriever = InMemoryPolicyRetriever(ROOT / "data" / "policies")
    assert retriever.retrieve("medical leave", 1)


def test_zoho_repositories_require_zoho_account_authentication() -> None:
    settings = Settings.from_yaml()
    settings = settings.model_copy(
        update={"adapters": {**settings.adapters, "employee_repo": "zoho_people"}}
    )
    try:
        build_container(settings)
    except ValueError as exc:
        assert "require auth: zoho_accounts" in str(exc)
    else:
        raise AssertionError("Zoho repositories were allowed with mock authentication")
