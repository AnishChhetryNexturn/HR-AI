from fastapi import FastAPI

from hr_ai.application.graph.main_graph import build_main_graph
from hr_ai.container import RuntimeContainer, build_container
from hr_ai.interfaces.api.routes_chat import router as chat_router
from hr_ai.interfaces.api.routes_health import router as health_router


def create_app(container: RuntimeContainer | None = None) -> FastAPI:
    """Create the API and initialize the graph with configured adapters."""
    resolved = container or build_container()
    app = FastAPI(title="HR-AI", version="0.1.0")
    app.state.container = resolved
    app.state.graph = build_main_graph(resolved)
    app.include_router(chat_router)
    app.include_router(health_router)
    return app


app = create_app()
