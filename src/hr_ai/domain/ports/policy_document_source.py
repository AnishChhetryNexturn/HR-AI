from typing import Protocol

from hr_ai.domain.entities.policy_document import PolicyDocument


class PolicyDocumentSource(Protocol):
    """Read-only source of employee-readable policy documents."""

    def list_documents(self, employee_id: str) -> list[PolicyDocument]: ...

    def read_text(self, employee_id: str, document_id: str) -> str: ...
