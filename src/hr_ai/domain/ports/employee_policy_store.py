from typing import Protocol

from hr_ai.domain.entities.policy import PolicyChunk


class EmployeePolicyStore(Protocol):
    """Persist and retrieve policy passages scoped to one employee."""

    def imported_document_ids(self, employee_id: str) -> set[str]: ...

    def imported_document_names(self, employee_id: str) -> dict[str, str]: ...

    def replace_documents(
        self,
        employee_id: str,
        documents: dict[str, list[PolicyChunk]],
    ) -> None: ...

    def retrieve(
        self,
        employee_id: str,
        query: str,
        limit: int | None,
        *,
        document_ids: set[str] | None = None,
    ) -> list[PolicyChunk]: ...
