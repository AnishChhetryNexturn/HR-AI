from typing import Protocol


class OAuthLogin(Protocol):
    """Start and complete an external OAuth login flow."""

    def begin_login(self) -> tuple[str, str]: ...

    def complete_login(self, code: str, state: str) -> str: ...

    def logout(self, session_id: str) -> None: ...
