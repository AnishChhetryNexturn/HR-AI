from datetime import UTC, datetime
from pathlib import Path

from hr_ai.domain.entities.policy_document import PolicyDocument


class MockPolicyDocumentSource:
    """Read-only fixture document source for mock authentication."""

    def __init__(self, fixture_dir: Path) -> None:
        self.fixture_dir = fixture_dir

    def list_documents(self, _employee_id: str) -> list[PolicyDocument]:
        documents: list[PolicyDocument] = []
        for path in sorted(self.fixture_dir.glob("*")):
            if path.is_file() and path.suffix.lower() in {".md", ".txt", ".pdf"}:
                documents.append(
                    PolicyDocument(
                        document_id=path.name,
                        name=path.name,
                        source="local_markdown",
                        updated_at=datetime.fromtimestamp(path.stat().st_mtime, UTC),
                    )
                )
        return documents

    def read_text(self, _employee_id: str, document_id: str) -> str:
        path = self.fixture_dir / document_id
        if path.parent != self.fixture_dir or not path.is_file():
            raise FileNotFoundError(document_id)
        if path.suffix.lower() == ".pdf":
            try:
                from pypdf import PdfReader
            except ImportError:
                return ""
            return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
        return path.read_text(encoding="utf-8")
