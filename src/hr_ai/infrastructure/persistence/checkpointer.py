from typing import Any


def create_checkpointer(adapter: str, database_url: str | None = None) -> Any:
    """Create the graph checkpoint saver configured for this runtime."""
    if adapter == "memory":
        from langgraph.checkpoint.memory import MemorySaver

        return MemorySaver()
    if adapter == "postgres":
        import os
        from typing import cast

        url = database_url or os.getenv("HR_AI_DATABASE_URL", "")
        if not url:
            raise ValueError("HR_AI_DATABASE_URL is required when database.mode=postgres")
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        pool = ConnectionPool(
            url,
            min_size=1,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        )
        saver = PostgresSaver(cast("Any", pool))
        saver.setup()
        return saver
    raise ValueError(f"Unknown checkpointer adapter {adapter!r}")
