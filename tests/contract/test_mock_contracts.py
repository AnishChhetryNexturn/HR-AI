from pathlib import Path

from hr_ai.infrastructure.auth.mock_auth import MockAuthenticator
from hr_ai.infrastructure.auth.mock_oauth_login import MockOAuthLogin
from hr_ai.infrastructure.hrms.mock.attendance import MockAttendanceRepository
from hr_ai.infrastructure.hrms.mock.employee import MockEmployeeRepository
from hr_ai.infrastructure.hrms.mock.leave import MockLeaveRepository
from hr_ai.infrastructure.hrms.mock.policy_documents import MockPolicyDocumentSource
from hr_ai.infrastructure.llm.fake_llm import FakeLLM
from hr_ai.infrastructure.persistence.memory_auditor import MemoryAuditor
from hr_ai.infrastructure.retrieval.in_memory.retriever import InMemoryPolicyRetriever
from tests.contract.base import (
    AttendanceRepositoryContract,
    AuditorContract,
    AuthenticatorContract,
    EmployeeRepositoryContract,
    LeaveRepositoryContract,
    LLMProviderContract,
    OAuthLoginContract,
    PolicyDocumentSourceContract,
    PolicyRetrieverContract,
)


def test_hrms_mock_adapters_satisfy_port_contracts() -> None:
    employees = MockEmployeeRepository()
    EmployeeRepositoryContract.verify(employees)
    LeaveRepositoryContract.verify(MockLeaveRepository())
    AttendanceRepositoryContract.verify(MockAttendanceRepository())


def test_local_service_adapters_satisfy_port_contracts(tmp_path: Path) -> None:
    PolicyRetrieverContract.verify(InMemoryPolicyRetriever(tmp_path))
    LLMProviderContract.verify(FakeLLM())
    AuditorContract.verify(MemoryAuditor())
    AuthenticatorContract.verify(MockAuthenticator("E1001"))
    OAuthLoginContract.verify(MockOAuthLogin())
    PolicyDocumentSourceContract.verify(MockPolicyDocumentSource())
