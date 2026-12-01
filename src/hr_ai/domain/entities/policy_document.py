from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class PolicyDocument(BaseModel):
    """Metadata for a policy document available to an employee."""

    model_config = ConfigDict(frozen=True)

    document_id: str
    name: str
    source: Literal["zoho_people", "local_markdown"]
    updated_at: datetime
    supported: bool = True
    category: str | None = None

    @property
    def importable(self) -> bool:
        return self.supported
