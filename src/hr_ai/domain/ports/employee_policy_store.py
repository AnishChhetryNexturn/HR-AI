from typing import Protocol

from hr_ai.domain.entities.policy import PolicyChunk


class EmployeePolicyStore(Protocol):
    """Persist and retrieve policy passages scoped to one employee."""

    def replace_documents(
        self,
        employee_id: str,
        documents: dict[str, list[PolicyChunk]],
    ) -> None: ...

    def retrieve(
        self,
        employee_id: str,
        query: str,
        limit: int,
    ) -> list[PolicyChunk]: ...
