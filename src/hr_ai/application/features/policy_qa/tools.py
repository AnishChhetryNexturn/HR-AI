from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.entities.policy_document import PolicyDocument


def retrieve_policy(
    services: RuntimeServices,
    query: str,
    employee_id: str,
    documents: list[PolicyDocument],
) -> list[PolicyChunk]:
    """Retrieve imported passages only for Zoho files in the employee's current catalog."""
    document_ids = {
        document.document_id
        for document in documents
        if document.source == "zoho_people" and document.importable
    }
    return services.employee_policy_store.retrieve(
        employee_id, query, services.retrieval_rules.result_limit, document_ids=document_ids
    )
