from collections.abc import Callable
from threading import RLock

from hr_ai.domain.ports.oauth_session_store import OAuthTokens


class MemoryOAuthSessionStore:
    def __init__(self) -> None:
        self._lock = RLock()
        self._sessions: dict[str, tuple[str, float, OAuthTokens]] = {}

    def create(
        self,
        session_id: str,
        employee_id: str,
        expires_at: float,
        tokens: OAuthTokens,
        *,
        now: float,
    ) -> None:
        with self._lock:
            self._sessions[session_id] = (employee_id, expires_at, tokens)

    def resolve(self, session_id: str, now: float) -> str | None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            if session[1] <= now:
                return None
            return session[0]

    def delete(self, session_id: str) -> None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                self._sessions[session_id] = (session[0], 0, session[2])

    def delete_employee_sessions(self, session_id: str, now: float) -> bool:
        with self._lock:
            employee_id = self.resolve(session_id, now)
            if employee_id is None:
                return False
            for key, value in self._sessions.items():
                if value[0] == employee_id:
                    self.delete(key)
            return True

    def revoke_expired(self, now: float, revoke: Callable[[OAuthTokens], bool]) -> None:
        with self._lock:
            expired = [(key, row[2]) for key, row in self._sessions.items() if row[1] <= now]
        for key, tokens in expired:
            if revoke(tokens):
                with self._lock:
                    self._sessions.pop(key, None)

    def tokens(
        self,
        employee_id: str,
        now: float,
        refresh: Callable[[OAuthTokens], OAuthTokens] | None = None,
    ) -> OAuthTokens:
        with self._lock:
            for session_id, (owner, expires_at, tokens) in reversed(self._sessions.items()):
                if owner == employee_id and expires_at > now:
                    if refresh is not None and tokens.expires_at <= now + 60:
                        tokens = refresh(tokens)
                        self._sessions[session_id] = (owner, expires_at, tokens)
                    return tokens
        raise PermissionError("Zoho employee session is unavailable")
