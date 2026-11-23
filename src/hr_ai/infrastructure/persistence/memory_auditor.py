from hr_ai.domain.entities.audit import AuditEvent


class MemoryAuditor:
    """Store audit events in memory for local runs and tests."""

    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> None:
        self.events.append(event)
