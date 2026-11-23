class ZohoLeaveRepository:
    """Not-yet-implemented Zoho People leave adapter."""

    def get_balance(self, employee_id: str, leave_type: str) -> None:
        # TODO(phase-2): Implement leave balance retrieval.
        raise NotImplementedError("Zoho People leave adapter is not implemented")

    def get_requests(self, employee_id: str) -> list[None]:
        # TODO(phase-2): Implement leave request retrieval.
        raise NotImplementedError("Zoho People leave adapter is not implemented")

    def create_request(self, request: object) -> None:
        # TODO(phase-2): Implement confirmed leave request creation.
        raise NotImplementedError("Zoho People leave adapter is not implemented")
