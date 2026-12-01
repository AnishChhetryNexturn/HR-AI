from hr_ai.application.policy_documents import PolicyDocumentSyncService
from hr_ai.application.runtime import RuntimeServices


def build_policy_document_sync_service(services: RuntimeServices) -> PolicyDocumentSyncService:
    embedder = services.embedding_provider
    return PolicyDocumentSyncService(services, embedder)
