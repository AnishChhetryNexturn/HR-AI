import json

import psycopg

from hr_ai.domain.entities.audit import AuditEvent


class PostgresAuditor:
    """PostgreSQL audit adapter skeleton."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def record(self, event: AuditEvent) -> None:
        with psycopg.connect(self.database_url) as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO audit_events
                    (event_id, employee_id, action, details, created_at)
                VALUES (%s, %s, %s, %s::jsonb, %s)
                ON CONFLICT (event_id) DO NOTHING
                """,
                (
                    event.event_id,
                    event.employee_id,
                    event.action,
                    json.dumps(event.details),
                    event.created_at,
                ),
            )
