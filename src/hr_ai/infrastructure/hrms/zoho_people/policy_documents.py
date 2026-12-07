import logging
from datetime import UTC, datetime
from io import BytesIO
from typing import Any

from hr_ai.domain.entities.policy_document import PolicyDocument
from hr_ai.infrastructure.hrms.zoho_people.client import ZohoPeopleClient

logger = logging.getLogger(__name__)
_EXCEL_EXTENSIONS = (".xlsx", ".xls", ".xlsm")
_SUPPORTED_EXTENSIONS = (".md", ".txt", ".pdf", ".docx", *_EXCEL_EXTENSIONS)


class ZohoPolicyDocumentSource:
    """Read policy documents through the existing Zoho People client."""

    def __init__(
        self,
        client: ZohoPeopleClient,
        config: dict[str, Any],
    ) -> None:
        self.client = client
        self.path = str(config.get("path", "/people/api/files/getAllFiles"))
        self.download_path = str(config.get("download_path", "/people/api/files/downloadFile"))
        self.file_type = str(config.get("file_type", "1"))
        self.page_size = int(config.get("page_size", 25))
        if self.page_size <= 0:
            raise ValueError("zoho.policy_documents.page_size must be greater than zero")
        self.date_format = str(config.get("date_format", "%m-%d-%Y"))
        self.file_id_parameter = str(config.get("file_id_parameter", "fileId"))
        extensions = config.get("allowed_extensions")
        self.allowed_extensions = (
            {str(extension).lower() for extension in extensions}
            if isinstance(extensions, list)
            else set(_SUPPORTED_EXTENSIONS)
        )
        mapping = config.get("fields", {})
        self.fields = mapping if isinstance(mapping, dict) else {}
        self._document_names: dict[str, str] = {}

    def _field(self, item: dict[str, Any], logical_name: str, default: str) -> str:
        mapped = self.fields.get(logical_name, default)
        value = item.get(str(mapped), "")
        return str(value) if value is not None else ""

    def list_documents(self, employee_id: str) -> list[PolicyDocument]:
        raw_items: list[Any] = []
        start = 0
        while True:
            payload = self.client.get(
                employee_id,
                self.path,
                params={
                    "fileType": self.file_type,
                    "start": str(start),
                    "limit": str(self.page_size),
                },
            )
            envelope = payload.get("response", payload)
            collection_field = str(self.fields.get("documents", "result"))
            value = envelope.get(collection_field) if isinstance(envelope, dict) else None
            if not isinstance(value, list):
                raise ValueError("Zoho Files API response did not contain a result list")
            raw_items.extend(value)
            if len(value) < self.page_size:
                break
            start += len(value)

        documents: list[PolicyDocument] = []
        for item in raw_items:
            if not isinstance(item, dict):
                raise ValueError("Zoho Files API returned an invalid file record")
            name = self._field(item, "name", "fileName")
            document_id = self._field(item, "document_id", "fileID")
            if not name or not document_id:
                continue
            category_name = self._field(item, "category", "fileCatName")
            supported = any(
                name.lower().endswith(extension) for extension in self.allowed_extensions
            )
            updated_raw = self._field(item, "updated_at", "fileDate")
            try:
                updated_at = datetime.fromisoformat(updated_raw.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                try:
                    updated_at = datetime.strptime(updated_raw, self.date_format).replace(
                        tzinfo=UTC
                    )
                except ValueError:
                    updated_at = datetime.now(UTC)
            documents.append(
                PolicyDocument(
                    document_id=document_id,
                    name=name,
                    source="zoho_people",
                    updated_at=updated_at,
                    supported=supported,
                    category=category_name or None,
                )
            )
            self._document_names[document_id] = name
        return documents

    def read_text(self, employee_id: str, document_id: str) -> str:
        document_name = self._document_names.get(document_id, document_id)
        content = self.client.download(
            employee_id,
            self.download_path,
            params={self.file_id_parameter: document_id},
        )
        suffix = document_name.lower()
        if suffix.endswith(_EXCEL_EXTENSIONS):
            try:
                return self._read_excel(content)
            except Exception as exc:
                logger.warning(
                    "Skipping policy document %s: Excel extraction failed (%s)",
                    document_name,
                    type(exc).__name__,
                )
                return ""
        if suffix.endswith(".pdf"):
            try:
                from pypdf import PdfReader
            except ImportError:
                logger.warning(
                    "Skipping policy document %s: PDF support is unavailable", document_name
                )
                return ""
            try:
                reader = PdfReader(BytesIO(content))
                text = "\n".join(page.extract_text() or "" for page in reader.pages)
                if not text.strip():
                    logger.warning(
                        "Skipping policy document %s: PDF contained no extractable text",
                        document_name,
                    )
                return text
            except Exception as exc:
                logger.warning(
                    "Skipping policy document %s: PDF text extraction failed (%s)",
                    document_name,
                    type(exc).__name__,
                )
                return ""
        if suffix.endswith(".docx"):
            try:
                from docx import Document
            except ImportError:
                logger.warning(
                    "Skipping policy document %s: Word support is unavailable", document_name
                )
                return ""
            try:
                document = Document(BytesIO(content))
                paragraphs = [paragraph.text for paragraph in document.paragraphs]
                paragraphs.extend(
                    cell.text
                    for table in document.tables
                    for row in table.rows
                    for cell in row.cells
                )
                return "\n\n".join(text for text in paragraphs if text.strip())
            except Exception as exc:
                logger.warning(
                    "Skipping policy document %s: Word text extraction failed (%s)",
                    document_name,
                    type(exc).__name__,
                )
                return ""
        if not (suffix.endswith(".md") or suffix.endswith(".txt")):
            logger.info("Skipping unsupported Zoho policy file %s", document_name)
            return ""
        try:
            return content.decode("utf-8")
        except UnicodeDecodeError:
            logger.warning("Skipping policy document %s: content is not UTF-8 text", document_name)
            return ""

    @staticmethod
    def _read_excel(content: bytes) -> str:
        from python_calamine import CalamineWorkbook, SheetTypeEnum

        rows = []
        with CalamineWorkbook.from_filelike(BytesIO(content)) as workbook:
            for metadata in workbook.sheets_metadata:
                if metadata.typ != SheetTypeEnum.WorkSheet:
                    continue
                sheet = workbook.get_sheet_by_name(metadata.name)
                headers: list[str] | None = None
                sheet_rows: list[str] = []
                for row_number, row in enumerate(sheet.iter_rows(), start=1):
                    cells = [ZohoPolicyDocumentSource._excel_cell_text(value) for value in row]
                    if not any(cells):
                        continue
                    if headers is None:
                        headers = cells
                        continue

                    fields = []
                    for index, value in enumerate(cells):
                        if value:
                            header = (
                                headers[index]
                                if index < len(headers) and headers[index]
                                else f"Column {index + 1}"
                            )
                            fields.append(f"{header}: {value}")
                    if fields:
                        sheet_rows.append(
                            f"Worksheet {metadata.name}, row {row_number}: "
                            + " | ".join(fields)
                        )

                if sheet_rows:
                    rows.extend(sheet_rows)
                elif headers is not None:
                    # Preserve a sheet that contains only a title/header row.
                    rows.append(
                        f"Worksheet {metadata.name}, row 1: "
                        + " | ".join(value for value in headers if value)
                    )
        return "\n\n".join(rows)

    @staticmethod
    def _excel_cell_text(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return " ".join(str(value).split())
