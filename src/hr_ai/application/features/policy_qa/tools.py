from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.policy import PolicyChunk


def retrieve_policy(
    services: RuntimeServices,
    query: str,
    employee_id: str | None = None,
) -> list[PolicyChunk]:
    """Retrieve policy evidence using configured result limits."""
    limit = services.retrieval_rules.result_limit
    shared_chunks = services.policy_retriever.retrieve(query, limit)
    employee_chunks = (
        services.employee_policy_store.retrieve(employee_id, query, limit)
        if employee_id is not None
        else []
    )
    return sorted(
        [*shared_chunks, *employee_chunks],
        key=lambda chunk: chunk.score,
        reverse=True,
    )[:limit]
