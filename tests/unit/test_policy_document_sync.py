from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from hr_ai.application.features.policy_qa.tools import retrieve_policy
from hr_ai.application.policy_documents import PolicyDocumentSyncService, chunk_document
from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.entities.policy_document import PolicyDocument
from hr_ai.infrastructure.hrms.zoho_people.policy_documents import ZohoPolicyDocumentSource
from hr_ai.infrastructure.persistence.sqlite_employee_policy_store import (
    SQLiteEmployeePolicyStore,
)
from hr_ai.infrastructure.retrieval.in_memory.retriever import InMemoryPolicyRetriever


class _DocumentSource:
    def list_documents(self, _employee_id: str) -> list[PolicyDocument]:
        return [
            PolicyDocument(
                document_id="annual-leave",
                name="Annual Leave Policy.md",
                source="zoho_people",
                updated_at=datetime.now(UTC),
            ),
            PolicyDocument(
                document_id="old-word-file",
                name="Legacy Policy.doc",
                source="zoho_people",
                updated_at=datetime.now(UTC),
                supported=False,
            ),
            PolicyDocument(
                document_id="payroll",
                name="Payroll Rules.docx",
                source="zoho_people",
                updated_at=datetime.now(UTC),
                category="Payroll",
            ),
        ]

    def read_text(self, _employee_id: str, document_id: str) -> str:
        assert document_id == "annual-leave"
        return "Annual leave provides 12 paid days each year."


class _Auditor:
    def __init__(self) -> None:
        self.events = []

    def record(self, event) -> None:
        self.events.append(event)


@pytest.mark.parametrize("extension", [".xlsx", ".xls", ".xlsm"])
def test_zoho_excel_policy_is_imported_and_retrievable(tmp_path: Path, extension: str) -> None:
    name = f"benefits-policy{extension}"
    workbook = (Path(__file__).parents[1] / "fixtures" / name).read_bytes()

    class ZohoFiles:
        def get(self, employee_id, _path, *, params):
            assert employee_id == "E1001"
            return {"response": {"result": [{"fileID": "excel-1", "fileName": name}]}}

        def download(self, employee_id, _path, *, params):
            assert employee_id == "E1001"
            assert params == {"fileId": "excel-1"}
            return workbook

    source = ZohoPolicyDocumentSource(ZohoFiles(), {})
    services = SimpleNamespace(
        policy_document_source=source,
        employee_policy_store=SQLiteEmployeePolicyStore(tmp_path / "policies.sqlite3"),
        retrieval_rules=SimpleNamespace(result_limit=4),
        auditor=_Auditor(),
    )
    sync = PolicyDocumentSyncService(services)
    catalog = sync.list_documents("E1001")
    assert catalog[0].importable
    assert [document.name for document in sync.sync("E1001", ["excel-1"])] == [name]
    for query, expected in (
        ("fitness allowance annual limit", "Benefit: Fitness allowance | Annual Limit: 5000"),
        ("employment type waiting period", "Employment Type: Full-time | Waiting Period: 90"),
    ):
        results = retrieve_policy(services, query, "E1001", catalog)
        assert any(chunk.source == name and expected in chunk.text for chunk in results)


def test_sync_makes_document_text_retrievable_with_file_name_citation(tmp_path: Path) -> None:
    (tmp_path / "shared.md").write_text("Shared policy covers approval requests.", encoding="utf-8")
    retriever = InMemoryPolicyRetriever(tmp_path)
    store_path = tmp_path / "employee-policies.sqlite3"
    employee_policy_store = SQLiteEmployeePolicyStore(store_path)
    auditor = _Auditor()
    services = SimpleNamespace(
        policy_document_source=_DocumentSource(),
        policy_retriever=retriever,
        employee_policy_store=employee_policy_store,
        retrieval_rules=SimpleNamespace(result_limit=4),
        auditor=auditor,
    )
    service = PolicyDocumentSyncService(services)

    imported = service.sync("E1001", ["annual-leave"])

    catalog = service.list_documents("E1001")
    results = retrieve_policy(
        services, "How many annual leave days are provided?", "E1001", catalog
    )
    assert [document.name for document in imported] == ["Annual Leave Policy.md"]
    assert results
    assert results[0].source == "Annual Leave Policy.md"
    assert results[0].text == "Annual leave provides 12 paid days each year."
    assert not employee_policy_store.retrieve("E1002", "annual leave days", 4)
    assert not retrieve_policy(services, "shared policy", "E1001", catalog)
    assert not retrieve_policy(services, "annual leave days", "E1001", [])
    employee_policy_store.replace_documents(
        "E1001",
        {
            "shared.md": [
                PolicyChunk(chunk_id="local-0", source="shared.md", text="Local rule", score=0)
            ]
        },
    )
    assert not retrieve_policy(services, "Local rule", "E1001", catalog)
    restored_store = SQLiteEmployeePolicyStore(store_path)
    assert restored_store.retrieve("E1001", "annual leave days", 4)
    assert auditor.events[0].action == "policy_documents_synced"
    with pytest.raises(ValueError, match="unsupported formats"):
        service.sync("E1001", ["old-word-file"])


def test_retrieval_ignores_question_stopwords_for_policy_match(tmp_path: Path) -> None:
    retriever = InMemoryPolicyRetriever(tmp_path)
    retriever.refresh(
        [
            PolicyChunk(
                chunk_id="certification-0",
                text="The certification policy covers approved professional courses.",
                source="Certification Policy.md",
                score=0,
            )
        ]
    )

    results = retriever.retrieve("What is the certification polocy?", 4)

    assert results
    assert results[0].source == "Certification Policy.md"


def test_chunk_document_normalizes_pdf_line_wraps_and_bounds_passage_size(
    tmp_path: Path,
) -> None:
    text = (
        "Remote work policy allows employees to work from home.\n"
        "Managers must approve remote schedules.\n\n"
        + ("Employees must follow security guidance while working remotely. " * 30)
    )

    chunks = chunk_document(text)

    assert len(chunks) > 1
    assert all(len(chunk) <= 1200 for chunk in chunks)
    assert chunks[0] == (
        "Remote work policy allows employees to work from home. "
        "Managers must approve remote schedules."
    )
    assert all("\n" not in chunk for chunk in chunks)

    retriever = InMemoryPolicyRetriever(tmp_path)
    retriever.refresh(
        [
            PolicyChunk(
                chunk_id=f"pdf-{index}",
                text=chunk,
                source="Remote Work Policy.pdf",
                score=0,
            )
            for index, chunk in enumerate(chunks)
        ]
    )
    results = retriever.retrieve(
        "How does the remote work policy handle managers approving schedules?",
        4,
    )

    assert results
    assert results[0].text == chunks[0]


def test_zoho_pdf_extraction_uses_listed_name_not_opaque_file_id(monkeypatch) -> None:
    class _Client:
        def get(self, _employee_id, path, params=None):
            assert path == "/people/api/files/getAllFiles"
            assert params == {"fileType": "1", "start": "0", "limit": "25"}
            return {
                "response": {
                    "result": [
                        {
                            "fileID": "file-123",
                            "fileName": "Policy.pdf",
                            "fileDate": "11-29-2016",
                            "fileCatName": "Company Policies",
                        }
                    ]
                }
            }

        def download(self, _employee_id, path, params=None):
            assert path == "/people/api/files/downloadFile"
            assert params == {"fileId": "file-123"}
            return b"pdf bytes"

    class _Page:
        def extract_text(self) -> str:
            return "Policy text from PDF."

    class _Reader:
        def __init__(self, _file) -> None:
            self.pages = [_Page()]

    monkeypatch.setattr("pypdf.PdfReader", _Reader)
    source = ZohoPolicyDocumentSource(
        _Client(),
        {
            "path": "/people/api/files/getAllFiles",
            "download_path": "/people/api/files/downloadFile",
            "category": "Company Policies",
            "fields": {
                "documents": "result",
                "document_id": "fileID",
                "name": "fileName",
                "updated_at": "fileDate",
                "category": "fileCatName",
            },
        },
    )
    documents = source.list_documents("E1001")

    assert source.read_text("E1001", documents[0].document_id) == "Policy text from PDF."


def test_zoho_file_inventory_marks_word_support_and_extracts_docx() -> None:
    from docx import Document

    word_file = BytesIO()
    word_document = Document()
    word_document.add_paragraph("Word policy text.")
    word_document.save(word_file)

    class _Client:
        def get(self, _employee_id, _path, params=None):
            return {
                "response": {
                    "result": [
                        {
                            "fileID": "docx-1",
                            "fileName": "Company Policy.docx",
                            "fileDate": "11-29-2016",
                            "fileCatName": "Company Policies",
                        },
                        {
                            "fileID": "doc-1",
                            "fileName": "Legacy Policy.doc",
                            "fileDate": "11-29-2016",
                            "fileCatName": "Company Policies",
                        },
                        {
                            "fileID": "other-category",
                            "fileName": "Payroll Rules.docx",
                            "fileDate": "11-29-2016",
                            "fileCatName": "Payroll",
                        },
                    ]
                }
            }

        def download(self, _employee_id, _path, params=None):
            assert params == {"fileId": "docx-1"}
            return word_file.getvalue()

    source = ZohoPolicyDocumentSource(
        _Client(),
        {
            "category": "Company Policies",
            "allowed_extensions": [".pdf", ".docx", ".txt", ".md"],
        },
    )

    documents = source.list_documents("E1001")

    assert [
        (document.name, document.supported, document.category, document.importable)
        for document in documents
    ] == [
        ("Company Policy.docx", True, "Company Policies", True),
        ("Legacy Policy.doc", False, "Company Policies", False),
        ("Payroll Rules.docx", True, "Payroll", True),
    ]
    assert [document.name for document in documents if document.importable] == [
        "Company Policy.docx",
        "Payroll Rules.docx",
    ]
    assert source.read_text("E1001", "docx-1") == "Word policy text."
