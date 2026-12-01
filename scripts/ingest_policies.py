"""Validate policy files and optionally ingest them into Postgres."""

import logging
from pathlib import Path

from hr_ai.container import build_container
from hr_ai.infrastructure.retrieval.in_memory.retriever import InMemoryPolicyRetriever

logger = logging.getLogger(__name__)


def main() -> None:
    """Load policy Markdown and upsert it only in postgres mode."""
    container = build_container()
    policy_dir = Path(__file__).resolve().parents[1] / "data" / "policies"
    chunks = InMemoryPolicyRetriever(policy_dir)._chunks
    mode = container.settings.database.get("mode", "memory")
    if mode != "postgres":
        logger.info("Validated %d local policy passages", len(chunks))
        return
    upsert = getattr(container.policy_retriever, "upsert", None)
    if upsert is None:
        raise RuntimeError("Postgres policy retriever does not support ingestion")
    embeddings = container.embedding_provider.embed([chunk.text for chunk in chunks])
    for chunk, embedding in zip(chunks, embeddings, strict=True):
        upsert(chunk.chunk_id, chunk.source, chunk.text, embedding)
    logger.info("Ingested %d policy passages", len(chunks))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
