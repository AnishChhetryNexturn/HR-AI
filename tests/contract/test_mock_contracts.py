from pathlib import Path

from hr_ai.domain.entities.employee import Employee
from hr_ai.infrastructure.auth.mock_auth import MockAuthenticator
from hr_ai.infrastructure.auth.mock_oauth_login import MockOAuthLogin
from hr_ai.infrastructure.hrms.mock.attendance import MockAttendanceRepository
from hr_ai.infrastructure.hrms.mock.employee import MockEmployeeRepository
from hr_ai.infrastructure.hrms.mock.leave import MockLeaveRepository
from hr_ai.infrastructure.hrms.mock.org_graph import MockOrganizationGraph
from hr_ai.infrastructure.hrms.mock.payroll import MockPayrollRepository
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
    OrganizationGraphContract,
    PayrollRepositoryContract,
    PolicyRetrieverContract,
)

ROOT = Path(__file__).parents[2]


def test_hrms_mock_adapters_satisfy_port_contracts() -> None:
    employees = MockEmployeeRepository()
    EmployeeRepositoryContract.verify(employees)
    LeaveRepositoryContract.verify(MockLeaveRepository())
    AttendanceRepositoryContract.verify(MockAttendanceRepository())
    PayrollRepositoryContract.verify(MockPayrollRepository())
    OrganizationGraphContract.verify(
        MockOrganizationGraph(
            {
                "E1001": employees.get_employee("E1001"),
                "E1002": Employee(
                    employee_id="E1002",
                    name="Taylor Lee",
                    email="taylor.lee@example.test",
                    department="People Operations",
                    job_title="People Manager",
                ),
            }
        )
    )


def test_local_service_adapters_satisfy_port_contracts() -> None:
    PolicyRetrieverContract.verify(InMemoryPolicyRetriever(ROOT / "data" / "policies"))
    LLMProviderContract.verify(FakeLLM())
    AuditorContract.verify(MemoryAuditor())
    AuthenticatorContract.verify(MockAuthenticator("E1001"))
    OAuthLoginContract.verify(MockOAuthLogin())
