import re

from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.policy import PolicyChunk
from hr_ai.domain.entities.policy_document import PolicyDocument


def asks_for_certification_catalog(question: str) -> bool:
    return bool(
        re.search(r"\bcertifications?\b", question, re.I)
        and re.search(
            r"\b(?:courses?|list|catalog(?:ue)?|available|offered|options)\b",
            question,
            re.I,
        )
        and not re.search(
            r"\b(?:import|sync|synchronize)\b|"
            r"\b(?:what is (?:the |our )?|tell me about (?:the |our )?)certification policy\b",
            question,
            re.I,
        )
    )


def select_certification_catalog(
    services: RuntimeServices, employee_id: str, documents: list[PolicyDocument]
) -> PolicyDocument | None:
    def is_catalog_name(name: str) -> bool:
        normalized_name = name.replace("_", " ").replace("-", " ")
        return name.casefold().endswith((".xlsx", ".xls", ".xlsm")) and bool(
            re.search(r"\bcertifications?\b|\blearning\s+register\b", normalized_name, re.I)
        )

    imported_names = services.employee_policy_store.imported_document_names(employee_id)
    candidates = [
        document
        for document in documents
        if document.name.casefold().endswith((".xlsx", ".xls", ".xlsm"))
        and (
            is_catalog_name(document.name)
            or is_catalog_name(imported_names.get(document.document_id, ""))
        )
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda document: document.updated_at)


def retrieve_policy(
    services: RuntimeServices,
    query: str,
    employee_id: str,
    documents: list[PolicyDocument],
    *,
    all_matches: bool = False,
) -> list[PolicyChunk]:
    """Retrieve imported passages only for Zoho files in the employee's current catalog."""
    document_ids = {
        document.document_id
        for document in documents
        if document.source == "zoho_people" and document.importable
    }
    return services.employee_policy_store.retrieve(
        employee_id,
        query,
        None if all_matches else services.retrieval_rules.result_limit,
        document_ids=document_ids,
    )
