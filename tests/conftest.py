from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from hr_ai.application.policy_documents import PolicyDocumentSyncService
from hr_ai.container import RuntimeContainer
from hr_ai.domain.entities.policy_document import PolicyDocument
from hr_ai.infrastructure.persistence.sqlite_employee_policy_store import SQLiteEmployeePolicyStore


@pytest.fixture
def zoho_policy_catalog(tmp_path: Path):
    def attach(container: RuntimeContainer, *, imported: bool = False) -> RuntimeContainer:
        texts = {
            "medical": ("ml_pl.md", "Medical leave requires approval. Medical leave is recorded."),
            "conduct": ("conduct.txt", "Employees must follow the conduct policy."),
            "leave": ("leave.md", "Annual leave requires approval."),
        }
        documents = [
            PolicyDocument(
                document_id=key, name=name, source="zoho_people", updated_at=datetime.now(UTC)
            )
            for key, (name, _) in texts.items()
        ]
        container.policy_document_source = SimpleNamespace(
            list_documents=lambda employee_id: documents if employee_id == "E1001" else [],
            read_text=lambda _employee_id, document_id: texts[document_id][1],
        )
        container.employee_policy_store = SQLiteEmployeePolicyStore(
            tmp_path / "test-policy.sqlite3"
        )
        if imported:
            PolicyDocumentSyncService(container).sync("E1001")
        return container

    return attach
