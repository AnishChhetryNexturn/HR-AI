from typing import Protocol

from hr_ai.domain.entities.audit import AuditEvent


class Auditor(Protocol):
    """Persist auditable actions."""

    def record(self, event: AuditEvent) -> None: ...
