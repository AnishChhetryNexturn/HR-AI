from pydantic import BaseModel


class PolicyQuestionInput(BaseModel):
    """Policy question schema; no employee identifier is accepted."""

    question: str
