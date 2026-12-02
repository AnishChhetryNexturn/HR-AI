from hr_ai.domain.entities.policy_document import PolicyDocument
from hr_ai.domain.errors import NotFoundError


class MockPolicyDocumentSource:
    """Expose an empty catalog when Zoho authentication is disabled."""

    def list_documents(self, _employee_id: str) -> list[PolicyDocument]:
        return []

    def read_text(self, _employee_id: str, _document_id: str) -> str:
        raise NotFoundError("Policy files require a Zoho People connection.")
