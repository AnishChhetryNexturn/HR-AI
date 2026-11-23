"""Validate policy files and prepare the local in-memory retrieval corpus."""

import logging

from hr_ai.container import build_container

logger = logging.getLogger(__name__)


def main() -> None:
    """Load policy Markdown to verify that the local corpus is available."""
    container = build_container()
    chunks = container.policy_retriever.retrieve("leave policy", 100)
    logger.info("Loaded %d policy passages", len(chunks))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
