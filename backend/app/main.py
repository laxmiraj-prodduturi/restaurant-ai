"""FastAPI application entry point: `uv run uvicorn app.main:app --reload`."""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.agents.chat import ChatService
from app.api.routes import router as api_router
from app.auth.routes import router as auth_router
from app.config import get_settings
from app.db import create_all, session_scope
from app.domain.common import DomainError
from app.observability.logging import configure_logging
from app.observability.tracing import configure_tracing
from app.seed import seed

settings = get_settings()
configure_logging(settings)
log = structlog.get_logger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_tracing(settings)  # before agents are built, so ADK is instrumented
    create_all()
    with session_scope() as db:
        seed(db)
    app.state.chat = ChatService()
    log.info("app.started", env=settings.env, model=settings.gemini_model, planner=settings.planner,
             llm_configured=settings.llm_configured)
    yield


app = FastAPI(title="Restaurant AI", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=False,
                   allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type", "X-Request-ID"])


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        log.exception("http.unhandled", method=request.method, path=request.url.path)
        response = JSONResponse({"detail": "Internal error", "request_id": request_id}, status_code=500)
    response.headers["X-Request-ID"] = request_id
    log.info("http.request", method=request.method, path=request.url.path, status=response.status_code,
             latency_ms=round((time.perf_counter() - started) * 1000, 1))
    return response


@app.exception_handler(DomainError)
async def domain_error_handler(_: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse({"detail": exc.message, **exc.to_dict()}, status_code=exc.http_status)


@app.get("/healthz", tags=["health"])
def healthz() -> dict:
    return {"status": "ok", "llm_configured": settings.llm_configured}


app.include_router(auth_router)
app.include_router(api_router)
