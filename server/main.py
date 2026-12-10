"""FastAPI application factory and ASGI entry point."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from server.analysis.service import AnalysisService
from server.api.routes import router
from server.config import database_path
from server.intelligence.service import IntelligenceService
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
    application.state.analysis_service = AnalysisService(repository)
    application.state.intelligence_service = IntelligenceService(repository)
    application.include_router(router)
    application.mount(
        "/static",
        StaticFiles(directory=str(Path(__file__).resolve().parents[1] / "web" / "static")),
        name="static",
    )
    return application


app = create_app()
