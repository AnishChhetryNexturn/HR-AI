"""Composition root: the only module that selects concrete adapters."""

import logging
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
from hr_ai.domain.ports.oauth_login import OAuthLogin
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
from hr_ai.infrastructure.auth.zoho_people_oauth import ZohoPeopleOAuthAuthenticator
from hr_ai.infrastructure.hrms.mock.attendance import MockAttendanceRepository
from hr_ai.infrastructure.hrms.mock.employee import MockEmployeeRepository
from hr_ai.infrastructure.hrms.mock.leave import MockLeaveRepository
from hr_ai.infrastructure.hrms.mock.org_graph import MockOrganizationGraph
from hr_ai.infrastructure.hrms.mock.payroll import MockPayrollRepository
from hr_ai.infrastructure.hrms.zoho_people.attendance import ZohoAttendanceRepository
from hr_ai.infrastructure.hrms.zoho_people.client import ZohoPeopleClient
from hr_ai.infrastructure.hrms.zoho_people.employee import ZohoEmployeeRepository
from hr_ai.infrastructure.hrms.zoho_people.leave import ZohoLeaveRepository
from hr_ai.infrastructure.hrms.zoho_people.payroll import ZohoPayrollRepository
from hr_ai.infrastructure.llm.factory import create_llm
from hr_ai.infrastructure.llm.fake_llm import FakeLLM, parse_scripted_responses
from hr_ai.infrastructure.llm.ollama_llm import OllamaLLM
from hr_ai.infrastructure.observability.logging import configure_logging
from hr_ai.infrastructure.persistence.checkpointer import create_checkpointer
from hr_ai.infrastructure.persistence.memory_auditor import MemoryAuditor
from hr_ai.infrastructure.persistence.postgres_auditor import PostgresAuditor
from hr_ai.infrastructure.retrieval.in_memory.retriever import InMemoryPolicyRetriever
from hr_ai.infrastructure.retrieval.pgvector.retriever import PgVectorPolicyRetriever
from hr_ai.settings import Settings

ROOT = Path(__file__).resolve().parents[2]
logger = logging.getLogger(__name__)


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
    oauth_login: OAuthLogin | None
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

    zoho_auth: ZohoPeopleOAuthAuthenticator | None = None
    oauth_login: OAuthLogin | None = None
    auth_name = _adapter_name(settings, "auth")
    if auth_name == "zoho_accounts" or not settings.features.get("payroll", True):
        if settings.features.get("payroll", True):
            logger.warning(
                "Disabling demo payroll and LOP features because no Zoho Payroll "
                "integration is configured"
            )
        settings.features["payroll"] = False
        settings.features["lop_analysis"] = False
    if auth_name == "mock":
        mock_employee_id = settings.auth.get("mock_employee_id")
        if not mock_employee_id:
            raise ValueError("auth.mock_employee_id must be configured for mock authentication")
        auth: Authenticator = MockAuthenticator(mock_employee_id)
    elif auth_name == "jwt":
        auth = JwtAuthenticator(settings.auth.get("jwt_secret", ""))
    elif auth_name == "zoho_accounts":
        zoho_auth = ZohoPeopleOAuthAuthenticator(
            client_id=settings.zoho.get("client_id", ""),
            client_secret=settings.zoho.get("client_secret", ""),
            accounts_url=settings.zoho.get("accounts_url", ""),
            people_url=settings.zoho.get("people_url", ""),
            redirect_uri=settings.zoho.get("redirect_uri", ""),
            scopes=settings.zoho.get("scopes", ""),
            oauth_state_ttl_seconds=int(settings.zoho.get("oauth_state_ttl_seconds", 0)),
            session_ttl_seconds=int(settings.zoho.get("session_ttl_seconds", 0)),
        )
        auth = zoho_auth
        oauth_login = zoho_auth
    else:
        raise ValueError(f"Unknown adapter {auth_name!r} configured for 'auth'")

    uses_zoho = any(
        _adapter_name(settings, key) == "zoho_people"
        for key in ("employee_repo", "leave_repo", "attendance_repo")
    )
    zoho_client: ZohoPeopleClient | None = None
    if uses_zoho:
        if zoho_auth is None:
            raise ValueError("Zoho People repositories require auth: zoho_accounts")
        zoho_client = ZohoPeopleClient(
            zoho_auth,
            settings.zoho.get("people_url", ""),
        )

    def mapping_config(key: str) -> dict[str, str]:
        value = settings.zoho.get(key, {})
        if not isinstance(value, dict) or not all(
            isinstance(name, str) and isinstance(field_name, str)
            for name, field_name in value.items()
        ):
            raise ValueError(f"zoho.{key} must be a mapping of strings")
        return value

    def list_config(key: str) -> set[str]:
        attendance = settings.zoho.get("attendance", {})
        values = attendance.get(key, []) if isinstance(attendance, dict) else []
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            raise ValueError(f"zoho.attendance.{key} must be a list of strings")
        return set(values)

    employee_factories: dict[str, Any] = {
        "mock": MockEmployeeRepository,
        "zoho_people": lambda: ZohoEmployeeRepository(
            _require_zoho_client(zoho_client),
            mapping_config("employee_fields"),
            mapping_config("profile_update_fields"),
        ),
    }
    leave_factories: dict[str, Any] = {
        "mock": MockLeaveRepository,
        "zoho_people": lambda: ZohoLeaveRepository(
            _require_zoho_client(zoho_client),
            mapping_config("leave_type_names"),
        ),
    }
    attendance_factories: dict[str, Any] = {
        "mock": MockAttendanceRepository,
        "zoho_people": lambda: ZohoAttendanceRepository(
            _require_zoho_client(zoho_client),
            list_config("present_statuses"),
            list_config("unpaid_statuses"),
            list_config("scheduled_statuses"),
        ),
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
    llm_factories: dict[str, Any] = {
        "fake": FakeLLM,
        "ollama": lambda _scripted: OllamaLLM(
            base_url=settings.llm.get("ollama_base_url", "http://localhost:11434"),
            models={
                role: model["name"]
                for role, model in settings.models.items()
                if model.get("provider") == "ollama"
            },
        ),
    }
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
        oauth_login=oauth_login,
        checkpointer=checkpointer,
        leave_rules=leave_rules,
        field_policy=field_policy,
        retrieval_rules=retrieval_rules,
        eligibility=EligibilityService(LeaveRuleEngine(leave_rules)),
        lop_analyzer=LopAnalyzer(),
        change_validator=ChangeValidator(field_policy),
        config_dir=config_dir,
    )


def _require_zoho_client(client: ZohoPeopleClient | None) -> ZohoPeopleClient:
    if client is None:
        raise ValueError("Zoho People adapters require auth: zoho_accounts")
    return client
