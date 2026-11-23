from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.policy import PolicyChunk


def retrieve_policy(services: RuntimeServices, query: str) -> list[PolicyChunk]:
    """Retrieve policy evidence using configured result limits."""
    return services.policy_retriever.retrieve(query, services.retrieval_rules.result_limit)
