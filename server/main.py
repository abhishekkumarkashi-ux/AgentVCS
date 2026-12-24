"""FastAPI application factory and ASGI entry point."""

from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
import sqlite3
import time

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from server.analysis.service import AnalysisService
from server.api.dashboard import DashboardSessions, pages
from server.api.orchestration_routes import orchestration_router
from server.api.routes import router
from server.config import database_path, load_and_validate_config
from server.intelligence.service import IntelligenceService
from server.orchestration.service import OrchestrationService
from server.observability import (
    MetricsRegistry,
    SlidingWindowRateLimiter,
    configure_logging,
    log_structured,
    resolve_correlation_id,
)
from server.services.core import CoreService
from server.storage.factory import create_repository
from server.version import __version__


def create_app(database: str | None = None) -> FastAPI:
    runtime_config = load_and_validate_config(database)
    repository = create_repository(database)
    disable_docs = runtime_config.disable_docs

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            repository.close()

    application = FastAPI(
        title="AgentVCS",
        description="A shared claims ledger and enforcement layer for AI coding agents.",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if disable_docs else "/docs",
        redoc_url=None if disable_docs else "/redoc",
        openapi_url=None if disable_docs else "/openapi.json",
    )
    logger = configure_logging()
    logger.setLevel(getattr(logging, runtime_config.log_level, logging.INFO))
    metrics = MetricsRegistry()
    rate_limiter = SlidingWindowRateLimiter(runtime_config.rate_limit_per_minute)
    application.state.runtime_config = runtime_config
    application.state.repository = repository
    application.state.dashboard_sessions = DashboardSessions()
    application.state.service = CoreService(repository)
    application.state.analysis_service = AnalysisService(repository)
    application.state.intelligence_service = IntelligenceService(repository)
    application.state.orchestration_service = OrchestrationService(
        repository,
        core_service=application.state.service,
        analysis_service=application.state.analysis_service,
        intelligence_service=application.state.intelligence_service,
    )
    application.state.logger = logger
    application.state.metrics = metrics
    application.state.rate_limiter = rate_limiter

    if runtime_config.allowed_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=list(runtime_config.allowed_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "X-Correlation-ID",
                "X-AgentVCS-Client",
                "Last-Event-ID",
            ],
        )

    @application.middleware("http")
    async def security_and_observability_middleware(request: Request, call_next):
        correlation_id = resolve_correlation_id(request.headers.get("x-correlation-id"))
        request.state.correlation_id = correlation_id
        started = time.perf_counter()
        is_mcp = request.headers.get("x-agentvcs-client", "").strip().lower() == "mcp"
        if rate_limiter.limit > 0 and request.url.path not in {"/healthz", "/readyz"}:
            client_key = request.client.host if request.client else "unknown"
            allowed, retry_after = rate_limiter.allow(client_key)
            if not allowed:
                latency_ms = (time.perf_counter() - started) * 1000.0
                metrics.record_request(429, latency_ms, is_mcp=is_mcp)
                limited = JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded", "correlation_id": correlation_id},
                    headers={"Retry-After": str(retry_after)},
                )
                limited.headers.setdefault("X-Correlation-ID", correlation_id)
                limited.headers.setdefault("X-Content-Type-Options", "nosniff")
                limited.headers.setdefault("X-Frame-Options", "DENY")
                limited.headers.setdefault("Cache-Control", "no-store")
                log_structured(
                    logger,
                    logging.WARNING,
                    "http.rate_limited",
                    correlation_id=correlation_id,
                    method=request.method,
                    path=request.url.path,
                    status_code=429,
                )
                return limited
        try:
            response = await call_next(request)
        except Exception as exc:
            latency_ms = (time.perf_counter() - started) * 1000.0
            metrics.record_request(500, latency_ms, is_mcp=is_mcp)
            log_structured(
                logger,
                logging.ERROR,
                "http.unhandled_error",
                correlation_id=correlation_id,
                method=request.method,
                path=request.url.path,
                error_type=type(exc).__name__,
                latency_ms=round(latency_ms, 3),
            )
            raise
        latency_ms = (time.perf_counter() - started) * 1000.0
        metrics.record_request(response.status_code, latency_ms, is_mcp=is_mcp)
        response.headers.setdefault("X-Correlation-ID", correlation_id)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy",
            "geolocation=(), microphone=(), camera=()",
        )
        if request.url.path == "/dashboard" or request.url.path.startswith("/dashboard/"):
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                "base-uri 'self'; form-action 'self'",
            )
        if not request.url.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-store")
        log_level = (
            logging.ERROR
            if response.status_code >= 500
            else (logging.WARNING if response.status_code >= 400 else logging.INFO)
        )
        if request.url.path not in {"/healthz", "/readyz"} or response.status_code >= 400:
            log_structured(
                logger,
                log_level,
                "http.request",
                correlation_id=correlation_id,
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                latency_ms=round(latency_ms, 3),
                client="mcp" if is_mcp else "http",
            )
        return response

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        correlation_id = getattr(request.state, "correlation_id", None)
        is_db_error = isinstance(exc, sqlite3.Error) or type(exc).__module__.startswith(("psycopg", "psycopg_pool"))
        log_structured(
            logger,
            logging.ERROR,
            "http.database_unavailable" if is_db_error else "http.exception",
            correlation_id=correlation_id,
            method=request.method,
            path=request.url.path,
            error_type=type(exc).__name__,
        )
        content = {"detail": "Database temporarily unavailable" if is_db_error else "Internal server error"}
        if correlation_id:
            content["correlation_id"] = correlation_id
        return JSONResponse(status_code=503 if is_db_error else 500, content=content)

    application.include_router(router)
    application.include_router(orchestration_router)
    application.include_router(pages)
    application.mount(
        "/static",
        StaticFiles(directory=str(Path(__file__).resolve().parents[1] / "web" / "static")),
        name="static",
    )
    return application


app = create_app()
