from hr_ai.domain.entities.audit import AuditEvent


class PostgresAuditor:
    """PostgreSQL audit adapter skeleton."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def record(self, event: AuditEvent) -> None:
        # TODO(phase-2): Persist the event using the configured database connection.
        raise NotImplementedError("PostgreSQL audit persistence is not initialized")
