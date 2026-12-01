from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.entities.policy_document import PolicyDocument
from hr_ai.domain.ports.embedding_provider import EmbeddingProvider


def chunk_document(text: str) -> list[str]:
    """Chunk policy text using the same paragraph boundary as Markdown ingestion."""
    return [
        paragraph.strip()
        for paragraph in text.split("\n\n")
        if paragraph.strip() and not paragraph.strip().startswith("#")
    ]


class PolicyDocumentSyncService:
    """Synchronize readable documents into the configured policy corpus."""

    def __init__(
        self,
        services: RuntimeServices,
        embedder: EmbeddingProvider,
    ) -> None:
        self.services = services
        self.embedder = embedder

    def list_documents(self, employee_id: str) -> list[PolicyDocument]:
        return self.services.policy_document_source.list_documents(employee_id)

    def sync(self, employee_id: str) -> list[PolicyDocument]:
        documents = self.services.policy_document_source.list_documents(employee_id)
        chunks: list[PolicyChunk] = []
        for document in documents:
            text = self.services.policy_document_source.read_text(employee_id, document.document_id)
            if not text.strip():
                continue
            for index, paragraph in enumerate(chunk_document(text)):
                chunks.append(
                    PolicyChunk(
                        chunk_id=f"{document.document_id}-{index}",
                        text=paragraph,
                        source=document.name,
                        score=0,
                    )
                )

        database_mode = self.services.settings.database.get("mode", "memory")
        if database_mode == "postgres":
            upsert = getattr(self.services.policy_retriever, "upsert", None)
            if upsert is None:
                raise RuntimeError("Postgres policy retriever does not support upsert")
            embeddings = self.embedder.embed([chunk.text for chunk in chunks])
            for chunk, embedding in zip(chunks, embeddings, strict=True):
                upsert(chunk.chunk_id, chunk.source, chunk.text, embedding)
        else:
            refresh = getattr(self.services.policy_retriever, "refresh", None)
            if refresh is not None:
                refresh(chunks)

        self.services.auditor.record(
            AuditEvent(
                employee_id=employee_id,
                action="policy_documents_synced",
                details={
                    "document_count": len(documents),
                    "chunk_count": len(chunks),
                },
            )
        )
        return documents
