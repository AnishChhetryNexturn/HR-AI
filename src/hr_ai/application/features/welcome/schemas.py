from pydantic import BaseModel


class WelcomeInput(BaseModel):
    """The welcome feature does not need user-provided tool arguments."""
