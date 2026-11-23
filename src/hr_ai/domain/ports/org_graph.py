from typing import Protocol


class OrganizationGraph(Protocol):
    """Read organizational relationships."""

    def get_manager_id(self, employee_id: str) -> str | None: ...
