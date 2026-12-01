"""Ports expected by application orchestration from the composition root."""

from pathlib import Path
from typing import Any, Protocol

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
from hr_ai.domain.rules.rule_models import FieldPolicy, LeaveRules, RetrievalRules
from hr_ai.domain.services.change_validator import ChangeValidator
from hr_ai.domain.services.eligibility_service import EligibilityService


class RuntimeServices(Protocol):
    """Narrow application-facing view of configured runtime dependencies."""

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
    leave_rules: LeaveRules
    field_policy: FieldPolicy
    retrieval_rules: RetrievalRules
    eligibility: EligibilityService
    change_validator: ChangeValidator
    settings: Any
    config_dir: Path
    checkpointer: Any
