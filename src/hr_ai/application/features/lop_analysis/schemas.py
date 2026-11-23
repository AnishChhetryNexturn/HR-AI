from pydantic import BaseModel


class LopInput(BaseModel):
    """The LOP tool uses the employee identity from verified graph state."""
