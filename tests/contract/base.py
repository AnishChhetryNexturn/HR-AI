"""Reusable behavioral contract checks for adapters implementing domain ports."""

from datetime import date

from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.domain.entities.leave import LeaveRequest
from hr_ai.domain.ports.attendance_repo import AttendanceRepository
from hr_ai.domain.ports.auditor import Auditor
from hr_ai.domain.ports.auth import Authenticator
from hr_ai.domain.ports.employee_repo import EmployeeRepository
from hr_ai.domain.ports.leave_repo import LeaveRepository
from hr_ai.domain.ports.llm_provider import LLMProvider
from hr_ai.domain.ports.oauth_login import OAuthLogin
from hr_ai.domain.ports.org_graph import OrganizationGraph
from hr_ai.domain.ports.payroll_repo import PayrollRepository
from hr_ai.domain.ports.policy_retriever import PolicyRetriever


class EmployeeRepositoryContract:
    """Assertions every employee repository adapter must satisfy."""

    @staticmethod
    def verify(repository: EmployeeRepository) -> None:
        employee = repository.get_employee("E1001")
        assert employee.employee_id == "E1001"
        assert repository.update_profile("E1001", {"phone": "555-0101"}).attributes["phone"] == (
            "555-0101"
        )


class LeaveRepositoryContract:
    """Assertions every leave repository adapter must satisfy."""

    @staticmethod
    def verify(repository: LeaveRepository) -> None:
        balance = repository.get_balance("E1001", "annual")
        assert balance.available_days >= 0
        assert isinstance(repository.get_requests("E1001"), list)
        request = LeaveRequest(
            employee_id="E1001",
            leave_type="annual",
            start_date=date(2027, 1, 4),
            end_date=date(2027, 1, 4),
            requested_days=1,
        )
        created = repository.create_request(request)
        assert created.employee_id == request.employee_id
        assert created.request_id is not None
        assert repository.get_request("E1001", created.request_id) == created


class AttendanceRepositoryContract:
    """Assertions every attendance repository adapter must satisfy."""

    @staticmethod
    def verify(repository: AttendanceRepository) -> None:
        record = repository.get_summary("E1001", date(2026, 10, 1), date(2026, 10, 31))
        assert record.scheduled_days >= record.present_days


class PayrollRepositoryContract:
    """Assertions every payroll repository adapter must satisfy."""

    @staticmethod
    def verify(repository: PayrollRepository) -> None:
        payslip = repository.get_payslip("E1001", "2026-10")
        assert payslip.net_pay == payslip.gross_pay - payslip.deductions


class PolicyRetrieverContract:
    """Assertions every policy retrieval adapter must satisfy."""

    @staticmethod
    def verify(retriever: PolicyRetriever) -> None:
        chunks = retriever.retrieve("medical leave", 1)
        assert len(chunks) <= 1
        if chunks:
            assert chunks[0].source and chunks[0].text


class LLMProviderContract:
    """Assertions every language-model adapter must satisfy."""

    @staticmethod
    def verify(provider: LLMProvider) -> None:
        assert isinstance(provider.generate("router", "test"), str)


class AuditorContract:
    """Assertions every audit adapter must satisfy."""

    @staticmethod
    def verify(auditor: Auditor) -> None:
        auditor.record(AuditEvent(employee_id="E1001", action="contract-test"))


class AuthenticatorContract:
    """Assertions every auth adapter must satisfy."""

    @staticmethod
    def verify(authenticator: Authenticator) -> None:
        assert authenticator.authenticate(None) == "E1001"


class OAuthLoginContract:
    """Assertions every interactive OAuth login adapter must satisfy."""

    @staticmethod
    def verify(oauth_login: OAuthLogin) -> None:
        _, state = oauth_login.begin_login()
        session_id = oauth_login.complete_login("contract-code", state)
        assert session_id
        oauth_login.logout(session_id)


class OrganizationGraphContract:
    """Assertions every organizational graph adapter must satisfy."""

    @staticmethod
    def verify(graph: OrganizationGraph) -> None:
        assert graph.get_manager_id("E1001") == "E1002"
