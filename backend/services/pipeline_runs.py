"""Helpers to create, finish, and export pipeline runs."""
from __future__ import annotations

import datetime
import json
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from sqlalchemy.orm import selectinload

from models import PipelineRun, Competitor, Source, Insight, Theme, ThemeInsight, ActionItem, Artifact
from fixtures.loader import FIXTURES_ROOT, export_run_bundle

logger = logging.getLogger(__name__)


async def start_run(
    db: AsyncSession,
    *,
    run_type: str,
    competitor_id: Optional[int] = None,
    mode: str = "live",
    fixture_id: Optional[str] = None,
) -> PipelineRun:
    run = PipelineRun(
        competitor_id=competitor_id,
        run_type=run_type,
        mode=mode,
        status="running",
        fixture_id=fixture_id,
        started_at=datetime.datetime.utcnow(),
    )
    db.add(run)
    await db.flush()
    return run


async def finish_run(
    db: AsyncSession,
    run: PipelineRun,
    *,
    status: str,
    message: str = "",
    sources_created: int = 0,
    insights_extracted: int = 0,
    themes_generated: int = 0,
    tool_calls: Optional[List[Dict[str, Any]]] = None,
    summary: Optional[Dict[str, Any]] = None,
    export: bool = True,
) -> PipelineRun:
    run.status = status
    run.message = message[:2000] if message else None
    run.sources_created = sources_created
    run.insights_extracted = insights_extracted
    run.themes_generated = themes_generated
    run.finished_at = datetime.datetime.utcnow()
    if tool_calls is not None:
        run.tool_calls_json = json.dumps(tool_calls)
    if summary is not None:
        run.summary_json = json.dumps(summary)

    if export and run.competitor_id and status in ("success", "warning"):
        try:
            path = await export_competitor_snapshot(db, run.competitor_id, run_id=f"run_{run.id}")
            run.export_path = str(path)
        except Exception as e:
            logger.warning(f"Failed to export run {run.id}: {e}")

    await db.flush()
    return run


async def export_competitor_snapshot(
    db: AsyncSession, competitor_id: int, run_id: Optional[str] = None
):
    comp = await db.get(Competitor, competitor_id)
    if not comp:
        raise ValueError("Competitor not found")

    sources = (
        await db.execute(select(Source).where(Source.competitor_id == competitor_id))
    ).scalars().all()
    insights = (
        await db.execute(select(Insight).where(Insight.competitor_id == competitor_id))
    ).scalars().all()
    themes = (
        await db.execute(select(Theme).where(Theme.competitor_id == competitor_id))
    ).scalars().all()

    insight_id_to_idx = {ins.id: i for i, ins in enumerate(insights)}
    themes_payload = []
    for t in themes:
        links = (
            await db.execute(select(ThemeInsight).where(ThemeInsight.theme_id == t.id))
        ).scalars().all()
        indices = [
            insight_id_to_idx[link.insight_id]
            for link in links
            if link.insight_id in insight_id_to_idx
        ]
        themes_payload.append({
            "name": t.name,
            "description": t.description,
            "sentiment": t.sentiment,
            "severity_score": t.severity_score,
            "frequency": t.frequency,
            "recency_days": t.recency_days,
            "is_weakness": t.is_weakness,
            "differentiation_move": t.differentiation_move,
            "insight_indices": indices,
        })

    artifact_payload = None
    actions = (
        await db.execute(
            select(ActionItem)
            .options(
                selectinload(ActionItem.artifact).selectinload(Artifact.evaluation),
            )
            .where(ActionItem.competitor_id == competitor_id)
        )
    ).scalars().all()
    for action in actions:
        if not action.artifact:
            continue
        art = action.artifact
        ev = art.evaluation
        try:
            citations = json.loads(art.citations) if art.citations else []
        except json.JSONDecodeError:
            citations = []
        artifact_payload = {
            "artifact_type": art.artifact_type,
            "theme_name": None,
            "content": art.content,
            "citations": citations,
            "evaluation": {
                "relevance": ev.relevance,
                "evidence_coverage": ev.evidence_coverage,
                "hallucination_risk": ev.hallucination_risk,
                "actionability": ev.actionability,
                "freshness": ev.freshness,
                "overall_score": ev.overall_score,
                "flagged": ev.flagged,
                "flag_reason": ev.flag_reason,
            } if ev else None,
        }
        break

    return export_run_bundle(
        FIXTURES_ROOT,
        competitor={
            "name": comp.name,
            "url": comp.url,
            "sector": comp.sector,
            "description": comp.description,
        },
        sources=[
            {"url": s.url, "source_type": s.source_type, "raw_content": (s.raw_content or "")[:5000]}
            for s in sources
        ],
        insights=[
            {
                "text": i.text,
                "sentiment": i.sentiment,
                "sentiment_score": i.sentiment_score,
                "persona": i.persona,
                "quote": i.quote,
                "confidence": i.confidence,
                "source_url": i.source_url,
            }
            for i in insights
        ],
        themes=themes_payload,
        artifact=artifact_payload,
        run_id=run_id,
    )
