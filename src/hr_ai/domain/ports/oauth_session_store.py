from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class OAuthTokens:
    email: str
    record_id: str
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float


class OAuthSessionStore(Protocol):
    def create(
        self,
        session_id: str,
        employee_id: str,
        expires_at: float,
        tokens: OAuthTokens,
        *,
        now: float,
    ) -> None: ...

    def resolve(self, session_id: str, now: float) -> str | None: ...

    def delete(self, session_id: str) -> None: ...

    def delete_employee_sessions(self, session_id: str, now: float) -> bool: ...

    def revoke_expired(self, now: float, revoke: Callable[[OAuthTokens], bool]) -> None: ...

    def tokens(
        self,
        employee_id: str,
        now: float,
        refresh: Callable[[OAuthTokens], OAuthTokens] | None = None,
    ) -> OAuthTokens: ...
