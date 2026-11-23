from typing import Any


def create_checkpointer(adapter: str) -> Any:
    """Create the graph checkpoint saver configured for this runtime."""
    if adapter == "memory":
        from langgraph.checkpoint.memory import MemorySaver

        return MemorySaver()
    if adapter == "postgres":
        # TODO(phase-2): Initialize and return a PostgreSQL LangGraph saver.
        raise NotImplementedError("PostgreSQL graph checkpointing is not initialized")
    raise ValueError(f"Unknown checkpointer adapter {adapter!r}")
