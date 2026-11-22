"""
RivalIQ Backend – Competitive Research Copilot
FastAPI server with agent pipeline, evaluation, and full CRUD.

Tech Stack:
  - Blaxel: Agent orchestration & model gateway (if configured)
  - Anthropic: LLM provider (Claude) for all agent logic
  - White Circle AI: Quality monitoring & evaluation (if configured)
  - Lovable: Frontend UI framework
"""
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from config import (
    BACKEND_PORT,
    ANTHROPIC_API_KEY,
    GEMINI_API_KEY,
    LLM_PROVIDER,
    USE_BLAXEL,
    USE_WHITECIRCLE,
    USE_FIXTURES,
    USE_TOOL_AGENT,
    USE_LANGFUSE,
    USE_GEMINI,
    BLAXEL_WORKSPACE,
)
from database import init_db

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events."""
    logger.info("Initializing database...")
    await init_db()

    # ── Report integration status ──────────────────────────
    if USE_GEMINI or (LLM_PROVIDER or "").lower() in ("gemini", "google"):
        if GEMINI_API_KEY:
            logger.info("LLM provider: Gemini (GEMINI_API_KEY set)")
        else:
            logger.error("LLM_PROVIDER=gemini but GEMINI_API_KEY is not set")
    elif ANTHROPIC_API_KEY:
        logger.info("LLM provider: Anthropic (ANTHROPIC_API_KEY set)")
    else:
        logger.error(
            "No LLM API key set — add GEMINI_API_KEY (LLM_PROVIDER=gemini) "
            "or ANTHROPIC_API_KEY to .env"
        )

    if USE_BLAXEL:
        logger.info(f"Blaxel integration ACTIVE (workspace: {BLAXEL_WORKSPACE})")
        logger.info("  → LLM calls routed through Blaxel model gateway")
    elif not USE_GEMINI:
        logger.info("Blaxel not configured — using direct Anthropic when keyed")

    if USE_WHITECIRCLE:
        logger.info("White Circle AI integration ACTIVE")
        logger.info("  → Artifact evaluation via White Circle guardrails")
    else:
        logger.info("White Circle AI not configured — using built-in LLM-as-judge")

    if USE_FIXTURES:
        logger.info("USE_FIXTURES=1 — pipelines replay golden fixtures (no scrape/LLM)")
    if USE_TOOL_AGENT and not USE_FIXTURES:
        logger.info("USE_TOOL_AGENT=1 — ingest uses Claude tool-calling agent loop")
    if USE_LANGFUSE:
        logger.info("Langfuse tracing ACTIVE")
    else:
        logger.info("Langfuse not configured — set LANGFUSE_* keys for observability")

    # Auto-seed golden fixture when running in fixture/demo mode with an empty DB
    if USE_FIXTURES:
        try:
            from database import async_session
            from models import Competitor
            from sqlalchemy import select, func
            from agents.orchestrator import get_orchestrator
            from fixtures.loader import get_default_fixture_id, load_fixture_run

            async with async_session() as db:
                count = (await db.execute(select(func.count(Competitor.id)))).scalar() or 0
                if count == 0:
                    fid = get_default_fixture_id()
                    data = load_fixture_run(fid)
                    meta = (data.get("manifest") or {}).get("competitor") or {}
                    comp = Competitor(
                        name=meta.get("name") or "Fixture Competitor",
                        url=meta.get("url"),
                        sector=meta.get("sector"),
                        description=meta.get("description"),
                    )
                    db.add(comp)
                    await db.flush()
                    await get_orchestrator()._ingest_from_fixture(db, comp.id, run_id=fid)
                    logger.info(f"Auto-seeded fixture '{fid}' into empty database")
        except Exception as e:
            logger.warning(f"Auto-seed skipped: {e}")

    logger.info("RivalIQ backend ready")
    yield
    logger.info("RivalIQ backend shutting down")


app = FastAPI(
    title="RivalIQ API",
    description="RivalIQ – Competitive Research Copilot",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routes
from routes.competitors import router as competitors_router
from routes.sources import router as sources_router
from routes.themes import router as themes_router
from routes.actions import router as actions_router
from routes.reports import router as reports_router
from routes.monitoring import router as monitoring_router
from routes.runs import router as runs_router

app.include_router(competitors_router)
app.include_router(sources_router)
app.include_router(themes_router)
app.include_router(actions_router)
app.include_router(reports_router)
app.include_router(monitoring_router)
app.include_router(runs_router)


@app.get("/api/health")
async def health_check():
    has_llm = bool(ANTHROPIC_API_KEY or GEMINI_API_KEY)
    mode = "fixture" if USE_FIXTURES else ("live" if has_llm else "no_api_key")
    provider = "gemini" if USE_GEMINI else ("anthropic" if ANTHROPIC_API_KEY else (LLM_PROVIDER or "none"))
    return {
        "status": "ok",
        "mode": mode,
        "llm_provider": provider,
        "version": "1.1.0",
        "integrations": {
            "blaxel": USE_BLAXEL,
            "anthropic": bool(ANTHROPIC_API_KEY),
            "gemini": bool(GEMINI_API_KEY),
            "whitecircle": USE_WHITECIRCLE,
            "langfuse": USE_LANGFUSE,
            "fixtures": USE_FIXTURES,
            "tool_agent": USE_TOOL_AGENT,
            "lovable": True,
        },
    }


@app.get("/api/config")
async def get_config():
    has_llm = bool(ANTHROPIC_API_KEY or GEMINI_API_KEY)
    mode = "fixture" if USE_FIXTURES else ("live" if has_llm else "no_api_key")
    provider = "gemini" if USE_GEMINI else ("anthropic" if ANTHROPIC_API_KEY else (LLM_PROVIDER or "none"))
    return {
        "mode": mode,
        "llm_provider": provider,
        "has_api_key": has_llm,
        "use_fixtures": USE_FIXTURES,
        "use_tool_agent": USE_TOOL_AGENT,
        "integrations": {
            "blaxel": USE_BLAXEL,
            "anthropic": bool(ANTHROPIC_API_KEY),
            "gemini": bool(GEMINI_API_KEY),
            "whitecircle": USE_WHITECIRCLE,
            "langfuse": USE_LANGFUSE,
            "lovable": True,
        },
    }


# ── Serve frontend static build (production) ──────────────────
# In production, the frontend is pre-built into ../frontend/dist.
# FastAPI serves it as a SPA with a catch-all fallback.
# This MUST be registered last so /api/* routes take priority.
_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if _FRONTEND_DIR.is_dir():
    from fastapi.responses import FileResponse

    # Serve Vite-hashed assets (JS, CSS, images)
    app.mount("/assets", StaticFiles(directory=str(_FRONTEND_DIR / "assets")), name="assets")

    @app.get("/{catch_all:path}")
    async def spa_fallback(catch_all: str):
        """Serve index.html for all non-API routes (SPA client-side routing)."""
        file = _FRONTEND_DIR / catch_all
        if catch_all and file.is_file():
            return FileResponse(file)
        return FileResponse(_FRONTEND_DIR / "index.html")

    logger.info(f"Serving frontend from {_FRONTEND_DIR}")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=BACKEND_PORT, reload=True)
