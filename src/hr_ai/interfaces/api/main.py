import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from hr_ai.application.graph.main_graph import build_main_graph
from hr_ai.container import RuntimeContainer, build_container
from hr_ai.domain.errors import IntegrationError
from hr_ai.infrastructure.auth.zoho_people_oauth import zoho_token_request_scope
from hr_ai.infrastructure.observability.timing import timed
from hr_ai.interfaces.api.routes_auth import router as auth_router
from hr_ai.interfaces.api.routes_chat import router as chat_router
from hr_ai.interfaces.api.routes_health import router as health_router
from hr_ai.interfaces.api.routes_hr import router as hr_router
from hr_ai.interfaces.api.routes_policies import router as policies_router

logger = logging.getLogger(__name__)


def create_app(container: RuntimeContainer | None = None) -> FastAPI:
    """Create the API and initialize the graph with configured adapters."""
    resolved = container or build_container()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if resolved.close_oauth_sessions is not None:
                resolved.close_oauth_sessions()

    app = FastAPI(
        title="HR-AI",
        version="0.1.0",
        description="Authenticated conversational HR assistant demo API",
        lifespan=lifespan,
    )
    app.state.container = resolved
    app.state.graph = build_main_graph(resolved)

    @app.middleware("http")
    async def scope_zoho_tokens(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        with zoho_token_request_scope():
            if request.method == "POST" and request.url.path == "/chat":
                with timed("chat.total"):
                    return await call_next(request)
            return await call_next(request)

    @app.exception_handler(IntegrationError)
    async def handle_integration_error(
        _request: Request,
        exc: IntegrationError,
    ) -> JSONResponse:
        logger.warning("External service request failed: %s", exc)
        if exc.provider_code == "gemini":
            if exc.status_code in {401, 403}:
                detail = (
                    "Gemini rejected the API key or the key lacks access. "
                    "Check the key and model access."
                )
            elif exc.status_code == 404:
                detail = "Gemini could not find the configured model. Check its model ID."
            elif exc.status_code == 429:
                detail = "Gemini quota or rate limit reached. Check your Google AI quota."
            elif exc.status_code is not None:
                detail = f"Gemini request failed with HTTP {exc.status_code}. Check server logs."
            else:
                detail = "Could not connect to Gemini. Check network access and server logs."
            return JSONResponse(status_code=502, content={"detail": detail})
        if exc.status_code == 403:
            return JSONResponse(
                status_code=403,
                content={
                    "detail": (
                        "You don't have permission to perform this action in Zoho People. "
                        "Please contact your administrator."
                    )
                },
            )
        if exc.status_code == 401:
            return JSONResponse(
                status_code=401,
                content={
                    "detail": (
                        "Zoho rejected this authorization. Sign in again; if the issue persists, "
                        "check that the required Zoho People API scopes and permissions "
                        "were granted."
                    )
                },
            )
        return JSONResponse(
            status_code=502,
            content={"detail": "Zoho People could not complete the request. Please try again."},
        )

    cors_origins = [
        origin.strip()
        for origin in os.getenv("HR_AI_CORS_ORIGINS", "").split(",")
        if origin.strip()
    ]
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.include_router(chat_router)
    app.include_router(auth_router)
    app.include_router(hr_router)
    app.include_router(policies_router)
    app.include_router(health_router)
    app.mount(
        "/",
        StaticFiles(directory=Path(__file__).with_name("web"), html=True),
        name="web",
    )
    return app


app = create_app()
