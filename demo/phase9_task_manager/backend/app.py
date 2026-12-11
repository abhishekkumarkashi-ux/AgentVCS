"""FastAPI application factory for the Phase 9 Team Task Manager."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import database_path
from .database import init_db
from .routes import router


def create_app(db_path: Path | None = None) -> FastAPI:
    """Create and initialize the Team Task Manager FastAPI application."""
    resolved_db = init_db(db_path or database_path())
    application = FastAPI(title="Phase 9 Team Task Manager", version="0.1.0")
    application.state.db_path = resolved_db
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type"],
    )
    application.include_router(router)
    return application


app = create_app()
