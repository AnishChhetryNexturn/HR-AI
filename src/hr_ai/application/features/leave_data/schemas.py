from pydantic import BaseModel


class LeaveDataInput(BaseModel):
    """No employee identity is accepted from tool arguments."""
