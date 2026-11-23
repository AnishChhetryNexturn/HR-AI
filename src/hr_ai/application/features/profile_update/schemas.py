from pydantic import BaseModel


class ProfileUpdateInput(BaseModel):
    """Profile field values; employee identity is supplied by the graph."""

    changes: dict[str, str]
