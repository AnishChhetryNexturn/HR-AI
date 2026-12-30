import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict

from cryptography.fernet import Fernet, InvalidToken
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import ConnectionPool

from hr_ai.domain.ports.oauth_session_store import OAuthTokens


def _session_hash(session_id: str) -> bytes:
    return hashlib.sha256(session_id.encode()).digest()


class PostgresOAuthSessionStore:
    def __init__(self, database_url: str, encryption_key: str) -> None:
        try:
            self._cipher = Fernet(encryption_key)
        except (ValueError, TypeError) as exc:
            raise ValueError(
                "Configure HR_AI_ZOHO_TOKEN_ENCRYPTION_KEY with a valid Fernet key"
            ) from exc
        self._database_url = database_url
        options = conninfo_to_dict(database_url)
        if options.get("host") not in {None, "localhost", "127.0.0.1", "::1"} and options.get(
            "sslmode"
        ) not in {"require", "verify-ca", "verify-full"}:
            self._database_url = make_conninfo(database_url, sslmode="require")
        self._pool = ConnectionPool(self._database_url, min_size=1, max_size=8, open=True)
        try:
            self._initialize_schema()
        except BaseException:
            self.close()
            raise

    def _initialize_schema(self) -> None:
        with self._pool.connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS zoho_oauth_sessions (
                    session_hash BYTEA PRIMARY KEY,
                    employee_id TEXT NOT NULL,
                    expires_at DOUBLE PRECISION NOT NULL,
                    created_at DOUBLE PRECISION NOT NULL,
                    encrypted_tokens BYTEA NOT NULL
                )
                """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS zoho_oauth_employee_created
                ON zoho_oauth_sessions (employee_id, created_at DESC)
                """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS zoho_oauth_expiry
                ON zoho_oauth_sessions (expires_at)
                """)

    def close(self) -> None:
        self._pool.close()

    def _encrypt(self, tokens: OAuthTokens) -> bytes:
        return self._cipher.encrypt(json.dumps(asdict(tokens)).encode())

    def create(
        self,
        session_id: str,
        employee_id: str,
        expires_at: float,
        tokens: OAuthTokens,
        *,
        now: float,
    ) -> None:
        with self._pool.connection() as conn:
            conn.execute(
                """
                INSERT INTO zoho_oauth_sessions
                    (session_hash, employee_id, expires_at, created_at, encrypted_tokens)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (_session_hash(session_id), employee_id, expires_at, now, self._encrypt(tokens)),
            )

    def resolve(self, session_id: str, now: float) -> str | None:
        with self._pool.connection() as conn:
            key = _session_hash(session_id)
            row = conn.execute(
                "SELECT employee_id FROM zoho_oauth_sessions "
                "WHERE session_hash = %s AND expires_at > %s",
                (key, now),
            ).fetchone()
            return str(row[0]) if row else None

    def delete(self, session_id: str) -> None:
        with self._pool.connection() as conn:
            conn.execute(
                "UPDATE zoho_oauth_sessions SET expires_at = 0 WHERE session_hash = %s",
                (_session_hash(session_id),),
            )

    def delete_employee_sessions(self, session_id: str, now: float) -> bool:
        with self._pool.connection() as conn:
            result = conn.execute(
                """
                UPDATE zoho_oauth_sessions SET expires_at = 0
                WHERE employee_id = (
                    SELECT employee_id FROM zoho_oauth_sessions
                    WHERE session_hash = %s AND expires_at > %s
                )
                """,
                (_session_hash(session_id), now),
            )
            return result.rowcount > 0

    def revoke_expired(self, now: float, revoke: Callable[[OAuthTokens], bool]) -> None:
        with self._pool.connection() as conn:
            keys = conn.execute(
                "SELECT session_hash FROM zoho_oauth_sessions WHERE expires_at <= %s", (now,)
            ).fetchall()
        for (key,) in keys:
            with self._pool.connection() as conn:
                row = conn.execute(
                    "SELECT encrypted_tokens FROM zoho_oauth_sessions "
                    "WHERE session_hash = %s AND expires_at <= %s FOR UPDATE SKIP LOCKED",
                    (key, now),
                ).fetchone()
                if row is None:
                    continue
                try:
                    tokens = OAuthTokens(**json.loads(self._cipher.decrypt(row[0])))
                except (InvalidToken, ValueError, TypeError):
                    continue
                if revoke(tokens):
                    conn.execute(
                        "DELETE FROM zoho_oauth_sessions WHERE session_hash = %s", (key,)
                    )

    def tokens(
        self,
        employee_id: str,
        now: float,
        refresh: Callable[[OAuthTokens], OAuthTokens] | None = None,
    ) -> OAuthTokens:
        with self._pool.connection() as conn:
            # Serialize refreshes for the selected session across workers.
            row = conn.execute(
                """
                SELECT session_hash, encrypted_tokens FROM zoho_oauth_sessions
                WHERE employee_id = %s AND expires_at > %s
                ORDER BY created_at DESC, session_hash LIMIT 1 FOR UPDATE
                """,
                (employee_id, now),
            ).fetchone()
            if row is None:
                raise PermissionError("Zoho employee session is unavailable")
            try:
                tokens = OAuthTokens(**json.loads(self._cipher.decrypt(row[1])))
            except (InvalidToken, ValueError, TypeError) as exc:
                raise PermissionError("Zoho session can no longer be read. Sign in again.") from exc
            if refresh is not None and tokens.expires_at <= now + 60:
                tokens = refresh(tokens)
                conn.execute(
                    "UPDATE zoho_oauth_sessions SET encrypted_tokens = %s WHERE session_hash = %s",
                    (self._encrypt(tokens), row[0]),
                )
            return tokens
