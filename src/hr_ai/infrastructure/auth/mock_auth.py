class MockAuthenticator:
    """Resolve a fixed local test identity."""

    def __init__(self, employee_id: str) -> None:
        self.employee_id = employee_id

    def authenticate(self, credential: str | None) -> str:
        return self.employee_id
