from pydantic import BaseModel, ConfigDict


class PolicySyncConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: bool = False
