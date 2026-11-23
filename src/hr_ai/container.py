"""Composition root: the only module that selects concrete adapters."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hr_ai.domain.ports.attendance_repo import AttendanceRepository
from hr_ai.domain.ports.auditor import Auditor
from hr_ai.domain.ports.auth import Authenticator
from hr_ai.domain.ports.employee_repo import EmployeeRepository
from hr_ai.domain.ports.leave_repo import LeaveRepository
from hr_ai.domain.ports.llm_provider import LLMProvider
from hr_ai.domain.ports.org_graph import OrganizationGraph
from hr_ai.domain.ports.payroll_repo import PayrollRepository
from hr_ai.domain.ports.policy_retriever import PolicyRetriever
from hr_ai.domain.rules.rule_engine import LeaveRuleEngine
from hr_ai.domain.rules.rule_loader import load_yaml_model
from hr_ai.domain.rules.rule_models import FieldPolicy, LeaveRules, RetrievalRules
from hr_ai.domain.services.change_validator import ChangeValidator
from hr_ai.domain.services.eligibility_service import EligibilityService
from hr_ai.domain.services.lop_analyzer import LopAnalyzer
from hr_ai.infrastructure.auth.jwt_auth import JwtAuthenticator
from hr_ai.infrastructure.auth.mock_auth import MockAuthenticator
from hr_ai.infrastructure.hrms.mock.attendance import MockAttendanceRepository
from hr_ai.infrastructure.hrms.mock.employee import MockEmployeeRepository
from hr_ai.infrastructure.hrms.mock.leave import MockLeaveRepository
from hr_ai.infrastructure.hrms.mock.org_graph import MockOrganizationGraph
from hr_ai.infrastructure.hrms.mock.payroll import MockPayrollRepository
from hr_ai.infrastructure.hrms.zoho_people.attendance import ZohoAttendanceRepository
from hr_ai.infrastructure.hrms.zoho_people.employee import ZohoEmployeeRepository
from hr_ai.infrastructure.hrms.zoho_people.leave import ZohoLeaveRepository
from hr_ai.infrastructure.hrms.zoho_people.payroll import ZohoPayrollRepository
from hr_ai.infrastructure.llm.factory import create_llm
from hr_ai.infrastructure.llm.fake_llm import FakeLLM, parse_scripted_responses
from hr_ai.infrastructure.observability.logging import configure_logging
from hr_ai.infrastructure.persistence.checkpointer import create_checkpointer
from hr_ai.infrastructure.persistence.memory_auditor import MemoryAuditor
from hr_ai.infrastructure.persistence.postgres_auditor import PostgresAuditor
from hr_ai.infrastructure.retrieval.in_memory.retriever import InMemoryPolicyRetriever
from hr_ai.infrastructure.retrieval.pgvector.retriever import PgVectorPolicyRetriever
from hr_ai.settings import Settings

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class RuntimeContainer:
    """Resolved dependencies and configuration for one application instance."""

    settings: Settings
    employee_repo: EmployeeRepository
    leave_repo: LeaveRepository
    attendance_repo: AttendanceRepository
    payroll_repo: PayrollRepository
    policy_retriever: PolicyRetriever
    llm: LLMProvider
    auditor: Auditor
    org_graph: OrganizationGraph
    auth: Authenticator
    checkpointer: Any
    leave_rules: LeaveRules
    field_policy: FieldPolicy
    retrieval_rules: RetrievalRules
    eligibility: EligibilityService
    lop_analyzer: LopAnalyzer
    change_validator: ChangeValidator
    config_dir: Path


def _adapter_name(settings: Settings, key: str) -> str:
    try:
        return settings.adapters[key]
    except KeyError as exc:
        raise ValueError(f"No adapter configured for port {key!r}") from exc


def build_container(settings: Settings | None = None) -> RuntimeContainer:
    """Build the application dependency graph from named YAML adapters."""
    settings = settings or Settings.from_yaml()
    config_dir = Path(settings.config_dir)
    if not config_dir.is_absolute():
        config_dir = ROOT / config_dir
    database_url = settings.database.get("url", "")

    employee_factories: dict[str, Any] = {
        "mock": MockEmployeeRepository,
        "zoho_people": ZohoEmployeeRepository,
    }
    leave_factories: dict[str, Any] = {
        "mock": MockLeaveRepository,
        "zoho_people": ZohoLeaveRepository,
    }
    attendance_factories: dict[str, Any] = {
        "mock": MockAttendanceRepository,
        "zoho_people": ZohoAttendanceRepository,
    }
    payroll_factories: dict[str, Any] = {
        "mock": MockPayrollRepository,
        "zoho_people": ZohoPayrollRepository,
    }

    def construct(registry: dict[str, Any], key: str, **kwargs: Any) -> Any:
        name = _adapter_name(settings, key)
        try:
            factory = registry[name]
        except KeyError as exc:
            raise ValueError(f"Unknown adapter {name!r} configured for {key!r}") from exc
        return factory(**kwargs)

    employee_repo = construct(employee_factories, "employee_repo")
    leave_repo = construct(leave_factories, "leave_repo")
    attendance_repo = construct(attendance_factories, "attendance_repo")
    payroll_repo = construct(payroll_factories, "payroll_repo")
    retriever_factories: dict[str, Any] = {
        "in_memory": InMemoryPolicyRetriever,
        "pgvector": PgVectorPolicyRetriever,
    }
    if _adapter_name(settings, "policy_retriever") == "in_memory":
        retriever_kwargs: dict[str, Any] = {"policy_dir": ROOT / "data" / "policies"}
    else:
        retriever_kwargs = {"database_url": database_url}
    policy_retriever = construct(
        retriever_factories,
        "policy_retriever",
        **retriever_kwargs,
    )
    llm_provider = _adapter_name(settings, "llm_provider")
    llm_factories: dict[str, Any] = {"fake": FakeLLM}
    llm = create_llm(
        llm_provider,
        llm_factories,
        parse_scripted_responses(os.getenv("HR_AI_FAKE_LLM_SCRIPT")),
    )
    auditor_factories = {
        "memory": MemoryAuditor,
        "postgres": PostgresAuditor,
    }
    auditor = construct(
        auditor_factories,
        "auditor",
        **(
            {"database_url": database_url}
            if _adapter_name(settings, "auditor") == "postgres"
            else {}
        ),
    )
    auth_factories = {
        "mock": MockAuthenticator,
        "jwt": JwtAuthenticator,
    }
    if _adapter_name(settings, "auth") == "mock":
        mock_employee_id = settings.auth.get("mock_employee_id")
        if not mock_employee_id:
            raise ValueError("auth.mock_employee_id must be configured for mock authentication")
        auth_kwargs: dict[str, Any] = {"employee_id": mock_employee_id}
    else:
        auth_kwargs = {"secret": os.getenv("HR_AI_JWT_SECRET", "")}
    auth = construct(
        auth_factories,
        "auth",
        **auth_kwargs,
    )
    checkpointer = create_checkpointer(_adapter_name(settings, "checkpointer"))

    leave_rules = load_yaml_model(config_dir / "leave_rules" / "ml_pl_rules.v1.yaml", LeaveRules)
    field_policy = load_yaml_model(config_dir / "field_policy.yaml", FieldPolicy)
    retrieval_rules = RetrievalRules.model_validate(settings.retrieval)
    logging_settings = settings.logging
    pii_patterns = logging_settings.get("pii_patterns", [])
    if not isinstance(pii_patterns, list) or not all(
        isinstance(pattern, str) for pattern in pii_patterns
    ):
        raise ValueError("logging.pii_patterns must be a list of strings")
    configure_logging(
        str(logging_settings.get("level", "INFO")),
        bool(logging_settings.get("mask_pii", True)),
        pii_patterns,
    )
    employees: dict[str, Any] = {}
    if isinstance(employee_repo, MockEmployeeRepository):
        employees = employee_repo._employees
    org_name = _adapter_name(settings, "org_graph")
    if org_name != "mock":
        raise ValueError(f"Unknown adapter {org_name!r} configured for 'org_graph'")
    org_graph = MockOrganizationGraph(employees)
    return RuntimeContainer(
        settings=settings,
        employee_repo=employee_repo,
        leave_repo=leave_repo,
        attendance_repo=attendance_repo,
        payroll_repo=payroll_repo,
        policy_retriever=policy_retriever,
        llm=llm,
        auditor=auditor,
        org_graph=org_graph,
        auth=auth,
        checkpointer=checkpointer,
        leave_rules=leave_rules,
        field_policy=field_policy,
        retrieval_rules=retrieval_rules,
        eligibility=EligibilityService(LeaveRuleEngine(leave_rules)),
        lop_analyzer=LopAnalyzer(),
        change_validator=ChangeValidator(field_policy),
        config_dir=config_dir,
    )
