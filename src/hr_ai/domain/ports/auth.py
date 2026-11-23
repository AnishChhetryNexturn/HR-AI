from typing import Protocol


class Authenticator(Protocol):
    """Resolve a verified identity from an authorization credential."""

    def authenticate(self, credential: str | None) -> str: ...
