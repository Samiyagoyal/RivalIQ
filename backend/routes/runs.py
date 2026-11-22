"""Pipeline run history + fixture seed/export APIs."""
from __future__ import annotations

import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from database import get_db
from models import PipelineRun, Competitor
from schemas import PipelineRunOut, FixtureRunOut, SeedFixtureResponse
from fixtures.loader import list_fixture_runs, load_fixture_run, get_default_fixture_id
from agents.orchestrator import get_orchestrator

router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.get("", response_model=List[PipelineRunOut])
async def list_runs(
    competitor_id: Optional[int] = None,
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    q = select(PipelineRun).order_by(PipelineRun.started_at.desc()).limit(limit)
    if competitor_id is not None:
        q = q.where(PipelineRun.competitor_id == competitor_id)
    rows = (await db.execute(q)).scalars().all()
    return [_to_out(r) for r in rows]


@router.get("/fixtures/list", response_model=List[FixtureRunOut])
async def fixtures_list():
    return [FixtureRunOut(**r) for r in list_fixture_runs()]


@router.post("/seed", response_model=SeedFixtureResponse)
async def seed_from_fixture(
    fixture_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Seed the database from a golden fixture (no API credits).
    Creates competitor + sources + insights + themes + sample artifact.
    """
    fid = fixture_id or get_default_fixture_id()
    try:
        data = load_fixture_run(fid)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))

    manifest = data.get("manifest") or {}
    comp_meta = manifest.get("competitor") or {}
    name = comp_meta.get("name") or f"Fixture {fid}"

    existing = (
        await db.execute(select(Competitor).where(Competitor.name == name))
    ).scalar_one_or_none()
    if existing:
        competitor_id = existing.id
    else:
        comp = Competitor(
            name=name,
            url=comp_meta.get("url"),
            sector=comp_meta.get("sector"),
            description=comp_meta.get("description"),
        )
        db.add(comp)
        await db.flush()
        competitor_id = comp.id

    orch = get_orchestrator()
    import config as cfg
    prev = cfg.FIXTURE_RUN_ID
    cfg.FIXTURE_RUN_ID = fid
    try:
        result = await orch._ingest_from_fixture(db, competitor_id, run_id=fid)
    finally:
        cfg.FIXTURE_RUN_ID = prev

    return SeedFixtureResponse(
        status=result.get("status", "success"),
        fixture_id=fid,
        competitor_id=competitor_id,
        competitor_name=name,
        sources_created=result.get("sources_created", 0),
        insights_extracted=result.get("insights_extracted", 0),
        themes_generated=result.get("themes_generated", 0),
        message=result.get("message", ""),
        pipeline_run_id=result.get("pipeline_run_id"),
    )


@router.get("/{run_id}", response_model=PipelineRunOut)
async def get_run(run_id: int, db: AsyncSession = Depends(get_db)):
    run = await db.get(PipelineRun, run_id)
    if not run:
        raise HTTPException(404, "Pipeline run not found")
    return _to_out(run)


@router.post("/{run_id}/export")
async def export_run(run_id: int, db: AsyncSession = Depends(get_db)):
    """Re-export a competitor snapshot for a past run (proof JSON on disk)."""
    from services.pipeline_runs import export_competitor_snapshot

    run = await db.get(PipelineRun, run_id)
    if not run:
        raise HTTPException(404, "Pipeline run not found")
    if not run.competitor_id:
        raise HTTPException(400, "Run has no competitor to export")
    path = await export_competitor_snapshot(db, run.competitor_id, run_id=f"run_{run.id}")
    run.export_path = str(path)
    await db.commit()
    return {"status": "ok", "export_path": str(path)}


def _to_out(r: PipelineRun) -> PipelineRunOut:
    tool_calls = None
    if r.tool_calls_json:
        try:
            tool_calls = json.loads(r.tool_calls_json)
        except json.JSONDecodeError:
            tool_calls = None
    return PipelineRunOut(
        id=r.id,
        competitor_id=r.competitor_id,
        run_type=r.run_type,
        mode=r.mode,
        status=r.status,
        fixture_id=r.fixture_id,
        trace_id=r.trace_id,
        export_path=r.export_path,
        sources_created=r.sources_created or 0,
        insights_extracted=r.insights_extracted or 0,
        themes_generated=r.themes_generated or 0,
        message=r.message,
        tool_calls=tool_calls,
        started_at=r.started_at,
        finished_at=r.finished_at,
    )
