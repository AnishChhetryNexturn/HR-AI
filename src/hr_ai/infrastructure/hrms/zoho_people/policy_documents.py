from datetime import UTC, datetime
from io import BytesIO
from typing import Any

from hr_ai.domain.entities.policy_document import PolicyDocument
from hr_ai.infrastructure.hrms.zoho_people.client import ZohoPeopleClient


class ZohoPolicyDocumentSource:
    """Read policy documents through the existing Zoho People client."""

    def __init__(
        self,
        client: ZohoPeopleClient,
        config: dict[str, Any],
    ) -> None:
        self.client = client
        self.path = str(config.get("path", "/api/files"))
        self.folder = str(config.get("folder", ""))
        extensions = config.get("allowed_extensions", [".md", ".txt", ".pdf"])
        self.allowed_extensions = (
            {str(extension).lower() for extension in extensions}
            if isinstance(extensions, list)
            else {".md", ".txt", ".pdf"}
        )
        mapping = config.get("fields", {})
        self.fields = mapping if isinstance(mapping, dict) else {}

    def _field(self, item: dict[str, Any], logical_name: str, default: str) -> str:
        mapped = self.fields.get(logical_name, default)
        value = item.get(str(mapped), "")
        return str(value) if value is not None else ""

    def list_documents(self, employee_id: str) -> list[PolicyDocument]:
        params: dict[str, str] = {}
        if self.folder:
            params["folder"] = self.folder
        payload = self.client.get(employee_id, self.path, params=params)
        raw_items: list[Any] = []
        collection_field = str(self.fields.get("documents", "documents"))
        value = payload.get(collection_field, payload)
        if isinstance(value, list):
            raw_items = value
        elif isinstance(value, dict):
            raw_items = [value]

        documents: list[PolicyDocument] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = self._field(item, "name", "name")
            document_id = self._field(item, "document_id", "document_id")
            if not name or not document_id:
                continue
            if not any(name.lower().endswith(extension) for extension in self.allowed_extensions):
                continue
            updated_raw = self._field(item, "updated_at", "updated_at")
            try:
                updated_at = datetime.fromisoformat(updated_raw.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                updated_at = datetime.now(UTC)
            documents.append(
                PolicyDocument(
                    document_id=document_id,
                    name=name,
                    source="zoho_people",
                    updated_at=updated_at,
                )
            )
        return documents

    def read_text(self, employee_id: str, document_id: str) -> str:
        params: dict[str, str] = {"document_id": document_id}
        payload = self.client.get_allowing_api_error_status(
            employee_id,
            self.path,
            params=params,
        )
        download_path = self._field(
            payload if isinstance(payload, dict) else {},
            "download_path",
            "download_path",
        )
        if not download_path:
            download_path = f"{self.path}/{document_id}/download"
        content = self.client.download(employee_id, download_path)
        suffix = document_id.lower()
        if suffix.endswith(".pdf"):
            try:
                from pypdf import PdfReader
            except ImportError:
                return ""
            try:
                reader = PdfReader(BytesIO(content))
                return "\n".join(page.extract_text() or "" for page in reader.pages)
            except Exception:
                return ""
        try:
            return content.decode("utf-8")
        except UnicodeDecodeError:
            return ""
