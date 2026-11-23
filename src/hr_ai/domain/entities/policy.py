from pydantic import BaseModel, ConfigDict


class PolicyChunk(BaseModel):
    """Retrieved policy passage and its provenance."""

    model_config = ConfigDict(frozen=True)

    chunk_id: str
    text: str
    source: str
    score: float
