import re

from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.entities.policy_document import PolicyDocument

_MAX_CHUNK_CHARS = 1200


def chunk_document(text: str) -> list[str]:
    """Normalize extracted text and split long paragraphs into retrievable passages."""
    chunks: list[str] = []
    for raw_paragraph in re.split(r"\n\s*\n", text):
        paragraph = " ".join(raw_paragraph.split())
        if not paragraph or paragraph.startswith("#"):
            continue
        while len(paragraph) > _MAX_CHUNK_CHARS:
            end = _MAX_CHUNK_CHARS
            sentence_end = max(
                paragraph.rfind(". ", 0, end),
                paragraph.rfind("? ", 0, end),
                paragraph.rfind("! ", 0, end),
            )
            if sentence_end >= _MAX_CHUNK_CHARS // 2:
                end = sentence_end + 1
            else:
                end = paragraph.rfind(" ", 0, end)
            if end <= 0:
                end = _MAX_CHUNK_CHARS
            chunks.append(paragraph[:end].strip())
            paragraph = paragraph[end:].strip()
        if paragraph:
            chunks.append(paragraph)
    return chunks


class PolicyDocumentSyncService:
    """Synchronize readable documents into employee-scoped persistent storage."""

    def __init__(self, services: RuntimeServices) -> None:
        self.services = services

    def list_documents(self, employee_id: str) -> list[PolicyDocument]:
        return [
            document
            for document in self.services.policy_document_source.list_documents(employee_id)
            if document.source == "zoho_people"
        ]

    def sync(
        self,
        employee_id: str,
        document_ids: list[str] | None = None,
    ) -> list[PolicyDocument]:
        documents = self.list_documents(employee_id)
        if document_ids is None:
            selected_documents = [document for document in documents if document.importable]
        else:
            if not document_ids:
                raise ValueError("Select at least one file to synchronize")
            if len(document_ids) != len(set(document_ids)):
                raise ValueError("The selected file list contains duplicate IDs")
            documents_by_id = {document.document_id: document for document in documents}
            missing_ids = [
                document_id for document_id in document_ids if document_id not in documents_by_id
            ]
            if missing_ids:
                raise ValueError("One or more selected files are no longer available")
            selected_documents = [documents_by_id[document_id] for document_id in document_ids]
            unsupported = [
                document.name for document in selected_documents if not document.importable
            ]
            if unsupported:
                raise ValueError(
                    "These selected files use unsupported formats and cannot be imported: "
                    + ", ".join(unsupported)
                )

        chunks_by_document: dict[str, list[PolicyChunk]] = {}
        imported_documents: list[PolicyDocument] = []
        for document in selected_documents:
            text = self.services.policy_document_source.read_text(employee_id, document.document_id)
            if not text.strip():
                continue
            document_chunks: list[PolicyChunk] = []
            for index, paragraph in enumerate(chunk_document(text)):
                document_chunks.append(
                    PolicyChunk(
                        chunk_id=f"{document.document_id}-{index}",
                        text=paragraph,
                        source=document.name,
                        score=0,
                    )
                )
            if document_chunks:
                chunks_by_document[document.document_id] = document_chunks
                imported_documents.append(document)

        if not chunks_by_document:
            raise ValueError(
                "No readable policy text was extracted from the available documents; "
                "nothing was indexed."
            )

        self.services.employee_policy_store.replace_documents(employee_id, chunks_by_document)
        chunk_count = sum(len(chunks) for chunks in chunks_by_document.values())

        self.services.auditor.record(
            AuditEvent(
                employee_id=employee_id,
                action="policy_documents_synced",
                details={
                    "document_count": len(imported_documents),
                    "chunk_count": chunk_count,
                },
            )
        )
        return imported_documents
