"""Composition root: the only module that selects concrete adapters."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hr_ai.domain.ports.attendance_repo import AttendanceRepository
from hr_ai.domain.ports.auditor import Auditor
from hr_ai.domain.ports.auth import Authenticator
from hr_ai.domain.ports.embedding_provider import EmbeddingProvider
from hr_ai.domain.ports.employee_policy_store import EmployeePolicyStore
from hr_ai.domain.ports.employee_repo import EmployeeRepository
from hr_ai.domain.ports.leave_repo import LeaveRepository
from hr_ai.domain.ports.llm_provider import LLMProvider
from hr_ai.domain.ports.oauth_login import OAuthLogin
from hr_ai.domain.ports.policy_document_source import PolicyDocumentSource
from hr_ai.domain.ports.policy_retriever import PolicyRetriever
from hr_ai.domain.rules.rule_engine import LeaveRuleEngine
from hr_ai.domain.rules.rule_loader import load_yaml_model
from hr_ai.domain.rules.rule_models import FieldPolicy, LeaveRules, RetrievalRules
from hr_ai.domain.services.change_validator import ChangeValidator
from hr_ai.domain.services.eligibility_service import EligibilityService
from hr_ai.infrastructure.auth.jwt_auth import JwtAuthenticator
from hr_ai.infrastructure.auth.mock_auth import MockAuthenticator
from hr_ai.infrastructure.auth.zoho_people_oauth import ZohoPeopleOAuthAuthenticator
from hr_ai.infrastructure.embeddings.fake_embedding import FakeEmbeddingProvider
from hr_ai.infrastructure.embeddings.gemini_embedding import GeminiEmbeddingProvider
from hr_ai.infrastructure.hrms.mock.attendance import MockAttendanceRepository
from hr_ai.infrastructure.hrms.mock.employee import MockEmployeeRepository
from hr_ai.infrastructure.hrms.mock.leave import MockLeaveRepository
from hr_ai.infrastructure.hrms.mock.policy_documents import MockPolicyDocumentSource
from hr_ai.infrastructure.hrms.zoho_people.attendance import ZohoAttendanceRepository
from hr_ai.infrastructure.hrms.zoho_people.client import ZohoPeopleClient
from hr_ai.infrastructure.hrms.zoho_people.employee import ZohoEmployeeRepository
from hr_ai.infrastructure.hrms.zoho_people.leave import ZohoLeaveRepository
from hr_ai.infrastructure.hrms.zoho_people.policy_documents import ZohoPolicyDocumentSource
from hr_ai.infrastructure.llm.factory import create_llm
from hr_ai.infrastructure.llm.fake_llm import FakeLLM, parse_scripted_responses
from hr_ai.infrastructure.llm.gemini_llm import GeminiLLM
from hr_ai.infrastructure.llm.ollama_llm import OllamaLLM
from hr_ai.infrastructure.observability.logging import configure_logging
from hr_ai.infrastructure.persistence.checkpointer import create_checkpointer
from hr_ai.infrastructure.persistence.memory_auditor import MemoryAuditor
from hr_ai.infrastructure.persistence.postgres_auditor import PostgresAuditor
from hr_ai.infrastructure.persistence.sqlite_employee_policy_store import (
    SQLiteEmployeePolicyStore,
)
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
    policy_retriever: PolicyRetriever
    employee_policy_store: EmployeePolicyStore
    llm: LLMProvider
    auditor: Auditor
    policy_document_source: PolicyDocumentSource
    embedding_provider: EmbeddingProvider
    auth: Authenticator
    oauth_login: OAuthLogin | None
    checkpointer: Any
    leave_rules: LeaveRules
    field_policy: FieldPolicy
    retrieval_rules: RetrievalRules
    eligibility: EligibilityService
    change_validator: ChangeValidator
    config_dir: Path


def _adapter_name(settings: Settings, key: str) -> str:
    try:
        return settings.adapters[key]
    except KeyError as exc:
        raise ValueError(f"No adapter configured for port {key!r}") from exc


def _initialize_postgres(database_url: str) -> None:
    """Fail fast when Postgres or pgvector/schema is unavailable."""
    from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

    import psycopg

    parsed = urlparse(database_url)
    host = (parsed.hostname or "").lower()
    if host not in {"localhost", "127.0.0.1", "::1"}:
        query = parse_qs(parsed.query)
        if str(query.get("sslmode", [""])[0]).lower() != "require":
            query["sslmode"] = ["require"]
            database_url = urlunparse(parsed._replace(query=urlencode(query, doseq=True)))
    try:
        with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
            cursor.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cursor.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            if cursor.fetchone() is None:
                raise RuntimeError("pgvector is not installed")
            schema_path = ROOT / "src" / "hr_ai" / "infrastructure" / "persistence" / "schema.sql"
            cursor.execute(schema_path.read_text(encoding="utf-8"))
    except psycopg.Error as exc:
        raise ValueError(f"Postgres startup initialization failed: {exc}") from exc


def build_container(settings: Settings | None = None) -> RuntimeContainer:
    """Build the application dependency graph from named YAML adapters."""
    settings = settings or Settings.from_yaml()
    config_dir = Path(settings.config_dir)
    if not config_dir.is_absolute():
        config_dir = ROOT / config_dir
    database_url = str(settings.database.get("url", "")).strip()
    database_mode = str(settings.database.get("mode", "memory")).lower()
    if database_mode not in {"memory", "postgres"}:
        raise ValueError("database.mode must be 'memory' or 'postgres'")
    if database_mode == "postgres":
        if not database_url:
            raise ValueError("HR_AI_DATABASE_URL is required when database.mode=postgres")
        settings.adapters["policy_retriever"] = "pgvector"
        settings.adapters["auditor"] = "postgres"
        settings.adapters["checkpointer"] = "postgres"
        _initialize_postgres(database_url)

    zoho_auth: ZohoPeopleOAuthAuthenticator | None = None
    oauth_login: OAuthLogin | None = None
    auth_name = _adapter_name(settings, "auth")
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
            settings.zoho.get("regularization_date_format", "%d-%b-%Y"),
        ),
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
    embedding_provider: EmbeddingProvider
    embedding_provider_name = str(settings.embeddings.get("provider", "fake"))
    embedding_dimension = int(settings.embeddings.get("dimension", 256))
    if embedding_provider_name == "gemini" and settings.gemini.get("api_key", ""):
        embedding_provider = GeminiEmbeddingProvider(
            api_key=settings.gemini.get("api_key", ""),
            model=str(settings.embeddings.get("model", "embedding-001")),
            dimension=embedding_dimension,
        )
    else:
        embedding_provider = FakeEmbeddingProvider(dimension=embedding_dimension)
    retriever_factories: dict[str, Any] = {
        "in_memory": InMemoryPolicyRetriever,
        "pgvector": PgVectorPolicyRetriever,
    }
    if _adapter_name(settings, "policy_retriever") == "in_memory":
        retriever_kwargs: dict[str, Any] = {"policy_dir": ROOT / "data" / "policies"}
    else:
        retriever_kwargs = {
            "database_url": database_url,
            "embedding_provider": embedding_provider,
            "rrf_k": int(settings.retrieval.get("rrf_k", 60)),
            "use_vector_search": not isinstance(embedding_provider, FakeEmbeddingProvider),
        }
    policy_retriever = construct(
        retriever_factories,
        "policy_retriever",
        **retriever_kwargs,
    )
    llm_provider = _adapter_name(settings, "llm_provider")

    def models_for(provider: str) -> dict[str, str]:
        return {
            role: model[provider] for role, model in settings.models.items() if provider in model
        }

    llm_factories: dict[str, Any] = {
        "fake": FakeLLM,
        "ollama": lambda _scripted: OllamaLLM(
            base_url=settings.llm.get("ollama_base_url", "http://localhost:11434"),
            models=models_for("ollama"),
        ),
        "gemini": lambda _scripted: GeminiLLM(
            api_key=settings.gemini.get("api_key", ""),
            models=models_for("gemini"),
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
    checkpointer = create_checkpointer(
        _adapter_name(settings, "checkpointer"),
        database_url if database_mode == "postgres" else None,
    )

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
    policy_document_source: PolicyDocumentSource
    if auth_name == "zoho_accounts":
        policy_document_source = ZohoPolicyDocumentSource(
            _require_zoho_client(zoho_client),
            settings.zoho.get("policy_documents", {}),
        )
    else:
        policy_document_source = MockPolicyDocumentSource(
            ROOT / "src" / "hr_ai" / "infrastructure" / "hrms" / "mock" / "data" / "policies"
        )
    employee_policy_store = SQLiteEmployeePolicyStore()
    return RuntimeContainer(
        settings=settings,
        employee_repo=employee_repo,
        leave_repo=leave_repo,
        attendance_repo=attendance_repo,
        policy_retriever=policy_retriever,
        employee_policy_store=employee_policy_store,
        llm=llm,
        auditor=auditor,
        policy_document_source=policy_document_source,
        embedding_provider=embedding_provider,
        auth=auth,
        oauth_login=oauth_login,
        checkpointer=checkpointer,
        leave_rules=leave_rules,
        field_policy=field_policy,
        retrieval_rules=retrieval_rules,
        eligibility=EligibilityService(LeaveRuleEngine(leave_rules)),
        change_validator=ChangeValidator(field_policy),
        config_dir=config_dir,
    )


def _require_zoho_client(client: ZohoPeopleClient | None) -> ZohoPeopleClient:
    if client is None:
        raise ValueError("Zoho People adapters require auth: zoho_accounts")
    return client
