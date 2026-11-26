"""FastAPI application entrypoint for the 100% Football Quant Local Platform."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.config import settings
from backend.database import SessionLocal, init_db
from backend.models import League
from backend.routers import (
    bot_control,
    matches,
    paper_betting,
    players,
    teams,
    value_bets,
)
from backend.services.bot_engine import start_scheduler, stop_scheduler
from backend.services.seed_mock import seed_database


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize SQLite WAL DB, seed deterministic mock data if needed, and manage scheduler."""
    init_db()
    if settings.DATA_MODE.strip().lower() == "mock":
        db = SessionLocal()
        try:
            if db.query(League).count() == 0:
                seed_database(db)
        finally:
            db.close()

    start_scheduler()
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
