"""FastAPI application entrypoint for the 100% Football Quant Local Platform."""

from __future__ import annotations

import logging
import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.config import settings
from backend.database import SessionLocal, init_db
from backend.routers import (
    bot_control,
    matches,
    paper_betting,
    players,
    teams,
    value_bets,
)
from backend.services.bot_engine import purge_mock_data, start_scheduler, stop_scheduler
from backend.services.seed_mock import ensure_mock_dataset

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize SQLite WAL DB, seed mock data or clean it out of live mode, start the bot."""
    init_db()
    db = SessionLocal()
    try:
        if settings.is_live:
            # Live data has its own SQLite file; drop mock rows if that file ever got them.
            removed = purge_mock_data(db)
            if removed:
                logger.info("Live mode: removed %d mock leagues from the live database.", removed)
        else:
            # Builds the demo on first start and rebuilds it when the bundled squads or the
            # simulation changed, or when its upcoming matches are already in the past.
            reason = ensure_mock_dataset(db)
            if reason is not None:
                logger.info("Demo dataset built (%s).", reason)
    finally:
        db.close()

    start_scheduler(run_immediately=settings.is_live)
    try:
        yield
    finally:
        stop_scheduler()


app = FastAPI(
    title="Football Quant Local Platform API",
    version="1.0.0",
    description="100% Football quantitative match modeling, discrete player props, EV+ radar & paper betting.",
    lifespan=lifespan,
)


def _json_safe(value: object) -> object:
    """Convert non-finite floats in validation payloads so 422 JSON responses never crash."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"detail": jsonable_encoder(_json_safe(exc.errors()))},
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(value_bets.router, prefix="/api")
app.include_router(matches.router, prefix="/api")
app.include_router(teams.router, prefix="/api")
app.include_router(players.router, prefix="/api")
app.include_router(paper_betting.router, prefix="/api")
app.include_router(bot_control.router, prefix="/api")


@app.get("/api/health")
def health_check() -> dict[str, str]:
    """Health check endpoint."""
    return {"status": "ok"}
