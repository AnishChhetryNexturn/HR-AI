from typing import Protocol

from hr_ai.domain.entities.policy import PolicyChunk


class PolicyRetriever(Protocol):
    """Retrieve policy passages relevant to a query."""

    def retrieve(self, query: str, limit: int) -> list[PolicyChunk]: ...
