"""FastAPI application factory and ASGI entry point."""

from fastapi import FastAPI

from server.api.routes import router
from server.config import database_path
from server.services.core import CoreService
from server.storage.sqlite_repo import SQLiteRepository


def create_app(database: str | None = None) -> FastAPI:
    repository = SQLiteRepository(database or database_path())
    application = FastAPI(
        title="AgentVCS",
        description="A shared claims ledger and enforcement layer for AI coding agents.",
        version="0.1.0",
    )
    application.state.repository = repository
    application.state.service = CoreService(repository)
    application.include_router(router)
    return application


app = create_app()
