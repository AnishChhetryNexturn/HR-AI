from secrets import token_urlsafe


class MockOAuthLogin:
    """In-memory OAuth login flow for adapter contract tests."""

    def __init__(self) -> None:
        self._states: set[str] = set()
        self._sessions: set[str] = set()

    def begin_login(self) -> tuple[str, str]:
        state = token_urlsafe(24)
        self._states.add(state)
        return "https://login.example.test/authorize", state

    def complete_login(self, code: str, state: str) -> str:
        if state not in self._states:
            raise PermissionError("Invalid OAuth state")
        self._states.remove(state)
        if not code:
            raise PermissionError("Authorization code is required")
        session_id = token_urlsafe(32)
        self._sessions.add(session_id)
        return session_id

    def logout(self, session_id: str) -> None:
        self._sessions.discard(session_id)

    def logout_everywhere(self, session_id: str) -> None:
        if session_id not in self._sessions:
            raise PermissionError("Invalid OAuth session")
        self._sessions.clear()
