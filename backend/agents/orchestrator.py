"""
Orchestrator – coordinates the full agent pipeline.
Supports: live LLM, fixture replay (USE_FIXTURES), and tool-calling agent (USE_TOOL_AGENT).
Pipeline: Collect → Cluster → (on action) Write → Evaluate
"""
import json
import logging
from typing import List, Dict, Any, Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

import os

from config import USE_FIXTURES, USE_TOOL_AGENT, FIXTURE_RUN_ID
from models import (
    Competitor, Source, Insight, Theme, ThemeInsight,
    ActionItem, Artifact, EvaluationScore,
)
from agents.collector import CollectorAgent
from agents.clusterer import ClustererAgent
from agents.writer import WriterAgent
from agents.evaluator import EvaluatorAgent
from agents.focus_scope import (
    focus_dict_from_competitor,
    format_focus_context,
    rank_chunks_by_focus,
)


def _focus_prompt_context(comp_name: str, focus: Dict[str, Any]) -> str:
    """Build binding SCOPED ANALYSIS CONTEXT for extract/cluster/writer prompts."""
    return format_focus_context(
        company=comp_name,
        focus_area=focus.get("focus_area"),
        our_angle=focus.get("our_angle"),
        key_questions=focus.get("key_questions") or [],
        sector=focus.get("sector"),
        description=focus.get("description"),
    )
from services.pipeline_runs import start_run, finish_run
from evals_capture import get_eval_session, assign_insight_theme_ids
from evals_capture.session import reset_eval_session


def _rivaliq_replay_id() -> str:
    """Read at call-time so scripts can set RIVALIQ_REPLAY after imports."""
    return os.getenv("RIVALIQ_REPLAY", "").strip()

logger = logging.getLogger(__name__)

_orchestrator: Optional["Orchestrator"] = None


def get_orchestrator() -> "Orchestrator":
    """Lazy singleton so CRUD routes work without loading agents at import time."""
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = Orchestrator()
    return _orchestrator


class Orchestrator:
    """Coordinates the full ingestion-to-artifact pipeline."""

    def __init__(self):
        self.collector = CollectorAgent()
        self.clusterer = ClustererAgent()
        self.writer = WriterAgent()
        self.evaluator = EvaluatorAgent()
        self._tool_agent = None

    def _get_tool_agent(self):
        if self._tool_agent is None:
            from agents.tool_agent import ToolCallingAgent
            self._tool_agent = ToolCallingAgent()
        return self._tool_agent

    async def _persist_insights_and_themes(
        self,
        db: AsyncSession,
        competitor_id: int,
        source_id: int,
        raw_insights: List[Dict[str, Any]],
        raw_themes: List[Dict[str, Any]],
        primary_url: Optional[str] = None,
    ) -> tuple:
        insight_objects = []
        for raw_ins in raw_insights:
            evidence = raw_ins.get("evidence")
            evidence_json = None
            if evidence is not None:
                evidence_json = (
                    evidence if isinstance(evidence, str) else json.dumps(evidence)
                )
            insight = Insight(
                source_id=source_id,
                competitor_id=competitor_id,
                text=raw_ins.get("text", ""),
                sentiment=raw_ins.get("sentiment", "neutral"),
                sentiment_score=raw_ins.get("sentiment_score", 0.0),
                persona=raw_ins.get("persona", "Unknown"),
                quote=raw_ins.get("quote", ""),
                confidence=raw_ins.get("confidence", 0.5),
                source_url=raw_ins.get("source_url") or (
                    primary_url if primary_url and primary_url != "manual" else None
                ),
                evidence_json=evidence_json,
            )
            db.add(insight)
            insight_objects.append(insight)
        await db.flush()

        themes_created = 0
        for raw_theme in raw_themes:
            theme = Theme(
                competitor_id=competitor_id,
                name=raw_theme.get("name", "Unnamed Theme"),
                description=raw_theme.get("description", ""),
                sentiment=raw_theme.get("sentiment", "neutral"),
                severity_score=raw_theme.get("severity_score", 0.0),
                frequency=raw_theme.get("frequency", 1),
                recency_days=raw_theme.get("recency_days", 0),
                is_weakness=raw_theme.get("is_weakness", False),
                differentiation_move=raw_theme.get("differentiation_move", ""),
            )
            db.add(theme)
            await db.flush()
            indices = raw_theme.get("insight_indices", [])
            for idx in indices:
                if 0 <= idx < len(insight_objects):
                    db.add(ThemeInsight(theme_id=theme.id, insight_id=insight_objects[idx].id))
            themes_created += 1
        return insight_objects, themes_created

    async def _ingest_from_fixture(
        self, db: AsyncSession, competitor_id: int, run_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Replay a golden fixture — no network, no LLM."""
        from fixtures.loader import load_fixture_run

        fid = run_id or FIXTURE_RUN_ID
        pipe_run = await start_run(
            db, run_type="ingest", competitor_id=competitor_id, mode="fixture", fixture_id=fid
        )
        try:
            data = load_fixture_run(fid)
        except FileNotFoundError as e:
            await finish_run(db, pipe_run, status="error", message=str(e), export=False)
            await db.commit()
            return {"status": "error", "message": str(e), "sources_created": 0,
                    "insights_extracted": 0, "themes_generated": 0}

        sources_created = 0
        first_source_id = None
        for src in data["sources"]:
            source = Source(
                competitor_id=competitor_id,
                url=src.get("url"),
                source_type=src.get("source_type", "fixture"),
                status="done",
                raw_content=(src.get("raw_content") or "")[:10000],
            )
            db.add(source)
            await db.flush()
            first_source_id = first_source_id or source.id
            sources_created += 1

        if first_source_id is None:
            source = Source(
                competitor_id=competitor_id,
                source_type="fixture",
                status="done",
                raw_content="(empty fixture)",
            )
            db.add(source)
            await db.flush()
            first_source_id = source.id
            sources_created = 1

        insight_objects, themes_created = await self._persist_insights_and_themes(
            db, competitor_id, first_source_id, data["insights"], data["themes"]
        )

        # Optional: materialize fixture artifact + evaluation for proof
        art = data.get("artifact") or {}
        if art.get("content") and themes_created:
            theme_row = (
                await db.execute(
                    select(Theme).where(Theme.competitor_id == competitor_id).limit(1)
                )
            ).scalar_one_or_none()
            if theme_row:
                action = ActionItem(
                    theme_id=theme_row.id,
                    competitor_id=competitor_id,
                    action_type=art.get("artifact_type", "battlecard"),
                    title=f"Fixture: {art.get('theme_name') or theme_row.name}",
                    status="done",
                )
                db.add(action)
                await db.flush()
                citations = art.get("citations", [])
                artifact = Artifact(
                    action_id=action.id,
                    content=art["content"],
                    artifact_type=art.get("artifact_type", "battlecard"),
                    citations=json.dumps(citations) if not isinstance(citations, str) else citations,
                    accepted=True,
                )
                db.add(artifact)
                await db.flush()
                ev = art.get("evaluation") or {}
                if ev:
                    db.add(EvaluationScore(
                        artifact_id=artifact.id,
                        relevance=ev.get("relevance", 0.5),
                        evidence_coverage=ev.get("evidence_coverage", 0.5),
                        hallucination_risk=ev.get("hallucination_risk", 0.5),
                        actionability=ev.get("actionability", 0.5),
                        freshness=ev.get("freshness", 0.5),
                        overall_score=ev.get("overall_score", 0.5),
                        flagged=ev.get("flagged", False),
                        flag_reason=ev.get("flag_reason"),
                    ))

        msg = f"Fixture '{fid}' loaded (no API calls)."
        result = {
            "status": "success",
            "sources_created": sources_created,
            "insights_extracted": len(insight_objects),
            "themes_generated": themes_created,
            "message": msg,
            "pipeline_run_id": pipe_run.id,
            "mode": "fixture",
        }
        await finish_run(
            db, pipe_run, status="success", message=msg,
            sources_created=sources_created,
            insights_extracted=len(insight_objects),
            themes_generated=themes_created,
            summary={"fixture_id": fid},
            export=False,
        )
        await db.commit()
        return result

    async def _collector_stage(
        self,
        *,
        urls: List[str],
        raw_texts: List[str],
        source_type: str,
        competitor_id: int,
        db: AsyncSession,
        run_id: str,
    ) -> Dict[str, Any]:
        """
        Fetch/scrub/chunk sources → structured chunks.json payload.
        Also creates Source rows (live path). Replay returns saved chunks only.
        """
        from datetime import datetime, timezone

        fetched_at = datetime.now(timezone.utc).isoformat()
        all_chunks: List[Dict[str, Any]] = []
        sources_payload: List[Dict[str, Any]] = []
        sources_created = 0
        errors: List[str] = []
        first_source_id: Optional[int] = None
        chunk_index = 0

        for url in urls:
            source = Source(
                competitor_id=competitor_id,
                url=url,
                source_type=source_type if source_type != "manual" else "web",
                status="processing",
            )
            db.add(source)
            await db.flush()
            try:
                scrape = await self.collector.scrape_url(url)
                text = self.collector.redact_pii(scrape.get("text") or "")
                detected_type = scrape.get("source_type") or "web"
                final_url = scrape.get("url") or url
                meta = {
                    "url": final_url,
                    "requested_url": scrape.get("requested_url") or url,
                    "source_type": detected_type,
                    "raw_content": text[:10000],
                    "scrape_method": scrape.get("scrape_method"),
                    "quality_status": scrape.get("quality_status"),
                    "usable_chars": scrape.get("usable_chars"),
                    "printable_ratio": scrape.get("printable_ratio"),
                    "http_status": scrape.get("http_status"),
                    "error_class": scrape.get("error_class"),
                    "url_class": scrape.get("url_class"),
                    "shallow": scrape.get("shallow"),
                    "dup_paragraph_ratio": scrape.get("dup_paragraph_ratio"),
                    "unique_sentence_count": scrape.get("unique_sentence_count"),
                    "publish_date": scrape.get("publish_date"),
                }
                if not scrape.get("ok") or not text.strip():
                    source.status = "failed"
                    source.error_message = (scrape.get("error") or "empty scrape")[:500]
                    source.source_type = detected_type
                    errors.append(
                        f"URL {url}: {scrape.get('error') or scrape.get('quality_status') or 'failed'}"
                    )
                    sources_payload.append({**meta, "raw_content": text[:10000]})
                    continue

                source.raw_content = text[:10000]
                source.source_type = detected_type
                source.url = final_url
                source.status = "done"
                structured = self.collector.build_structured_chunks(
                    text,
                    source_url=final_url,
                    run_id=run_id,
                    start_index=chunk_index,
                    fetched_at=fetched_at,
                )
                chunk_index += len(structured)
                for ch in structured:
                    ch["db_source_id"] = source.id
                all_chunks.extend(structured)
                sources_payload.append(meta)
                first_source_id = first_source_id or source.id
                sources_created += 1
            except Exception as e:
                source.status = "failed"
                source.error_message = str(e)[:500]
                errors.append(f"URL {url}: {str(e)[:200]}")
                sources_payload.append({
                    "url": url,
                    "source_type": "web",
                    "raw_content": "",
                    "scrape_method": None,
                    "quality_status": "failed",
                    "error_class": "failed",
                    "error": str(e)[:200],
                })
                logger.error(f"Failed to fetch {url}: {e}")

        for raw in raw_texts:
            source = Source(
                competitor_id=competitor_id,
                source_type="manual",
                status="processing",
            )
            db.add(source)
            await db.flush()
            try:
                text, stype = self.collector.parse_raw_text(raw)
                text = self.collector.redact_pii(text)
                source.raw_content = text[:10000]
                source.status = "done"
                structured = self.collector.build_structured_chunks(
                    text, source_url="manual", run_id=run_id, start_index=chunk_index, fetched_at=fetched_at
                )
                chunk_index += len(structured)
                for ch in structured:
                    ch["db_source_id"] = source.id
                all_chunks.extend(structured)
                sources_payload.append({
                    "url": None, "source_type": "manual", "raw_content": text[:10000],
                })
                first_source_id = first_source_id or source.id
                sources_created += 1
            except Exception as e:
                source.status = "failed"
                source.error_message = str(e)[:500]
                errors.append(f"Raw text: {str(e)[:200]}")

        await db.flush()
        return {
            "chunks": all_chunks,
            "sources": sources_payload,
            "sources_created": sources_created,
            "errors": errors,
            "first_source_id": first_source_id,
        }

    async def _clusterer_stage(
        self,
        *,
        chunks: List[Dict[str, Any]],
        competitor_name: str,
        run_id: str,
        focus: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Extract insights + cluster themes; attach stable IDs + validate evidence.
        Focus/context is injected into every extract and cluster prompt.
        """
        from agents.content_gate import assess_content
        from agents.citation_validator import validate_insights

        focus = focus or {}
        focus_context = _focus_prompt_context(competitor_name, focus)

        gate = assess_content(chunks)
        use = gate["usable_chunks"][:10]
        chunk_ids = [c["chunk_id"] for c in use]

        if gate["flagged"] or not use:
            logger.warning(
                f"content_gate flagged run={run_id}: {gate.get('reason')} "
                f"(usable={gate['n_usable_chunks']}/{gate['n_input_chunks']})"
            )
            reason = gate.get("reason") or "no usable chunks"
            return {
                "insights": [],
                "themes": [],
                "chunk_ids": chunk_ids,
                "content_flagged": True,
                "content_flag_reason": f"insufficient source content: {reason}",
                "content_gate": gate,
            }

        from agents.content_gate import apply_thin_input_caps

        # Per-chunk extract so evidence stays specific (not all chunks on every insight)
        raw_insights = await self.clusterer.extract_insights_from_chunks(
            use,
            competitor_name,
            focus_context=focus_context,
            focus=focus,
        )
        raw_insights, cit_stats = validate_insights(raw_insights, use, drop_empty=True)

        # Cap insight volume before clustering when source text is thin
        total_chars = gate.get("total_usable_chars") or sum(
            len(c.get("text") or "") for c in use
        )
        raw_insights, _, pre_cap_stats = apply_thin_input_caps(
            raw_insights, [], total_chars
        )

        raw_themes = await self.clusterer.cluster_into_themes(
            raw_insights,
            competitor_name,
            focus_context=focus_context,
            focus=focus,
        )
        raw_insights, raw_themes, cap_stats = apply_thin_input_caps(
            raw_insights, raw_themes, total_chars
        )
        # Prefer post-cluster stats; keep pre-cap insight truncation note
        if pre_cap_stats.get("capped"):
            cap_stats["insights_pre_cluster_capped"] = True

        insights, themes = assign_insight_theme_ids(
            raw_insights, raw_themes, chunk_ids=chunk_ids, run_id=run_id
        )
        return {
            "insights": insights,
            "themes": themes,
            "chunk_ids": chunk_ids,
            "content_flagged": False,
            "content_gate": gate,
            "citation_stats": cit_stats,
            "thin_input_caps": cap_stats,
            "focus_context_applied": bool(focus_context),
        }

    def _resolve_and_persist_focus(
        self,
        comp: Competitor,
        *,
        focus_area: Optional[str] = None,
        our_angle: Optional[str] = None,
        key_questions: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Merge request focus with stored competitor fields; persist when request sends any."""
        stored = focus_dict_from_competitor(comp)
        fa = (focus_area or "").strip() or stored.get("focus_area") or None
        if our_angle is not None:
            oa = (our_angle or "").strip() or None
        else:
            oa = stored.get("our_angle") or None
        if key_questions is not None:
            kq = [str(q).strip() for q in key_questions if str(q).strip()]
        else:
            kq = list(stored.get("key_questions") or [])

        if focus_area is not None or our_angle is not None or key_questions is not None:
            if fa:
                comp.focus_area = fa
            if our_angle is not None:
                comp.our_angle = oa
            if key_questions is not None:
                comp.key_questions = json.dumps(kq) if kq else None

        return {
            "focus_area": fa,
            "our_angle": oa,
            "key_questions": kq,
            "sector": getattr(comp, "sector", None) or stored.get("sector"),
            "description": getattr(comp, "description", None) or stored.get("description"),
        }

    def _apply_focus_rank(
        self,
        chunks: List[Dict[str, Any]],
        focus: Dict[str, Any],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        ranked, stats = rank_chunks_by_focus(
            chunks,
            focus.get("focus_area"),
            our_angle=focus.get("our_angle"),
            key_questions=focus.get("key_questions") or [],
            sector=focus.get("sector"),
            description=focus.get("description"),
        )
        return ranked, stats

    # ── Full Ingestion Pipeline ──────────────────────────────
    async def ingest_sources(
        self,
        db: AsyncSession,
        competitor_id: int,
        urls: List[str],
        raw_texts: List[str],
        source_type: str = "manual",
        focus_area: Optional[str] = None,
        our_angle: Optional[str] = None,
        key_questions: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Run full pipeline: fetch URLs / process raw text → extract insights → cluster themes.
        Uses fixtures when USE_FIXTURES=1; tool-calling agent when USE_TOOL_AGENT=1.
        Eval: RIVALIQ_CAPTURE / RIVALIQ_REPLAY via stage boundary (evals/fixtures/).
        Stage 2: optional focus_area soft-ranks chunks before clustering.
        """
        comp = await db.get(Competitor, competitor_id)
        if not comp:
            return {"status": "error", "message": f"Competitor {competitor_id} not found"}

        focus = self._resolve_and_persist_focus(
            comp,
            focus_area=focus_area,
            our_angle=our_angle,
            key_questions=key_questions,
        )

        if USE_FIXTURES and not _rivaliq_replay_id():
            return await self._ingest_from_fixture(db, competitor_id)

        # Fresh eval session per ingest (reads RIVALIQ_* env)
        reset_eval_session()
        eval_sess = get_eval_session(reset=True)
        if eval_sess.active:
            eval_sess.begin(
                competitor={
                    "id": comp.id,
                    "name": comp.name,
                    "url": comp.url,
                    "sector": comp.sector,
                    "description": comp.description,
                    **focus,
                },
                extra_meta={"urls": urls, "raw_text_count": len(raw_texts)},
            )
            eval_sess.save_input({
                "competitor": {
                    "id": comp.id,
                    "name": comp.name,
                    "url": comp.url,
                    "sector": comp.sector,
                    "description": comp.description,
                },
                "urls": urls,
                "raw_texts": raw_texts,
                "source_type": source_type,
                "focus_area": focus.get("focus_area"),
                "our_angle": focus.get("our_angle"),
                "key_questions": focus.get("key_questions") or [],
            })

        # Eval capture/replay always uses scripted stages (USE_TOOL_AGENT forced off in config)
        if eval_sess.active:
            mode = "replay" if eval_sess.is_replay else "capture"
            pipe_run = await start_run(
                db, run_type="ingest", competitor_id=competitor_id, mode=mode,
                fixture_id=eval_sess.run_id,
            )
            try:
                collector_out = await eval_sess.run_stage(
                    "chunks",
                    lambda: self._collector_stage(
                        urls=urls,
                        raw_texts=raw_texts,
                        source_type=source_type,
                        competitor_id=competitor_id,
                        db=db,
                        run_id=eval_sess.run_id,
                    ),
                )
                # On replay, recreate Source rows from saved payload if needed
                if eval_sess.is_replay:
                    first_source_id = None
                    for src in collector_out.get("sources") or []:
                        source = Source(
                            competitor_id=competitor_id,
                            url=src.get("url"),
                            source_type=src.get("source_type", "replay"),
                            status="done",
                            raw_content=(src.get("raw_content") or "")[:10000],
                        )
                        db.add(source)
                        await db.flush()
                        first_source_id = first_source_id or source.id
                    if first_source_id is None:
                        source = Source(
                            competitor_id=competitor_id,
                            source_type="replay",
                            status="done",
                            raw_content="(replay)",
                        )
                        db.add(source)
                        await db.flush()
                        first_source_id = source.id
                    collector_out["first_source_id"] = first_source_id
                    collector_out["sources_created"] = len(collector_out.get("sources") or []) or 1
                    collector_out.setdefault("errors", [])

                if not collector_out.get("chunks"):
                    msg = "; ".join(collector_out.get("errors") or []) or "No content"
                    await finish_run(
                        db, pipe_run, status="error", message=msg, export=False,
                        sources_created=collector_out.get("sources_created", 0),
                    )
                    await db.commit()
                    return {
                        "status": "error",
                        "sources_created": collector_out.get("sources_created", 0),
                        "insights_extracted": 0,
                        "themes_generated": 0,
                        "message": msg,
                        "pipeline_run_id": pipe_run.id,
                        "eval_run_id": eval_sess.run_id,
                    }

                ranked_chunks, focus_rank = self._apply_focus_rank(
                    collector_out["chunks"], focus
                )
                collector_out["chunks"] = ranked_chunks
                collector_out["focus_rank"] = focus_rank

                cluster_out = await eval_sess.run_stage(
                    "insights",
                    lambda: self._clusterer_stage(
                        chunks=collector_out["chunks"],
                        competitor_name=comp.name,
                        run_id=eval_sess.run_id,
                        focus=focus,
                    ),
                )
                insight_objects, themes_created = await self._persist_insights_and_themes(
                    db,
                    competitor_id,
                    collector_out["first_source_id"],
                    cluster_out.get("insights") or [],
                    cluster_out.get("themes") or [],
                    (collector_out["chunks"][0]["source_url"] if collector_out["chunks"] else None),
                )
                errors = list(collector_out.get("errors") or [])
                content_flagged = bool(cluster_out.get("content_flagged"))
                if content_flagged:
                    reason = (
                        cluster_out.get("content_flag_reason")
                        or "insufficient source content"
                    )
                    if "insufficient source content" not in reason.lower():
                        reason = f"insufficient source content: {reason}"
                    errors.append(reason)
                status = "warning" if content_flagged else "success"
                msg = (
                    f"Eval {'replay' if eval_sess.is_replay else 'capture'} "
                    f"run_id={eval_sess.run_id}. "
                    + (
                        "insufficient source content"
                        if content_flagged and not (cluster_out.get("insights") or [])
                        else (f"Errors: {'; '.join(errors)}" if errors else "OK")
                    )
                )
                await finish_run(
                    db, pipe_run, status=status, message=msg,
                    sources_created=collector_out.get("sources_created", 0),
                    insights_extracted=len(insight_objects),
                    themes_generated=themes_created,
                    summary={
                        "eval_run_id": eval_sess.run_id,
                        "mode": mode,
                        "content_flagged": content_flagged,
                        "citation_stats": cluster_out.get("citation_stats"),
                        "focus_rank": focus_rank,
                        "focus_area": focus.get("focus_area"),
                    },
                )
                await db.commit()
                return {
                    "status": status,
                    "sources_created": collector_out.get("sources_created", 0),
                    "insights_extracted": len(insight_objects),
                    "themes_generated": themes_created,
                    "message": msg,
                    "pipeline_run_id": pipe_run.id,
                    "eval_run_id": eval_sess.run_id,
                    "mode": mode,
                    "content_flagged": content_flagged,
                    "focus_rank": focus_rank,
                }
            except Exception as e:
                logger.exception("Eval ingest failed")
                await finish_run(db, pipe_run, status="error", message=str(e)[:500], export=False)
                await db.commit()
                return {
                    "status": "error",
                    "sources_created": 0,
                    "insights_extracted": 0,
                    "themes_generated": 0,
                    "message": str(e)[:500],
                    "pipeline_run_id": pipe_run.id,
                    "eval_run_id": eval_sess.run_id,
                }

        mode = "agent" if USE_TOOL_AGENT else "live"
        pipe_run = await start_run(
            db, run_type="ingest", competitor_id=competitor_id, mode=mode
        )

        # ── Tool-calling agent path ──────────────────────────
        if USE_TOOL_AGENT:
            try:
                agent = self._get_tool_agent()
                agent_result = await agent.run_ingest(
                    comp.name, urls=urls, raw_texts=raw_texts, sector=comp.sector or ""
                )
                sources_created = 0
                first_source_id = None
                for url in urls:
                    source = Source(
                        competitor_id=competitor_id,
                        url=url,
                        source_type="agent",
                        status="done",
                        raw_content="(fetched via tool agent)",
                    )
                    db.add(source)
                    await db.flush()
                    first_source_id = first_source_id or source.id
                    sources_created += 1
                for raw in raw_texts:
                    source = Source(
                        competitor_id=competitor_id,
                        source_type="manual",
                        status="done",
                        raw_content=raw[:10000],
                    )
                    db.add(source)
                    await db.flush()
                    first_source_id = first_source_id or source.id
                    sources_created += 1
                if first_source_id is None:
                    source = Source(
                        competitor_id=competitor_id,
                        source_type="agent",
                        status="done",
                        raw_content=agent_result.get("summary", "")[:10000],
                    )
                    db.add(source)
                    await db.flush()
                    first_source_id = source.id
                    sources_created = 1

                insight_objects, themes_created = await self._persist_insights_and_themes(
                    db, competitor_id, first_source_id,
                    agent_result.get("insights", []),
                    agent_result.get("themes", []),
                )
                msg = agent_result.get("summary") or "Tool-calling agent ingest complete."
                await finish_run(
                    db, pipe_run, status="success", message=msg,
                    sources_created=sources_created,
                    insights_extracted=len(insight_objects),
                    themes_generated=themes_created,
                    tool_calls=agent_result.get("tool_calls"),
                )
                await db.commit()
                return {
                    "status": "success",
                    "sources_created": sources_created,
                    "insights_extracted": len(insight_objects),
                    "themes_generated": themes_created,
                    "message": msg,
                    "pipeline_run_id": pipe_run.id,
                    "mode": "agent",
                    "tool_calls": len(agent_result.get("tool_calls") or []),
                }
            except Exception as e:
                logger.exception("Tool agent ingest failed; falling back to scripted pipeline")
                await finish_run(
                    db, pipe_run, status="error", message=f"Agent failed: {e}", export=False
                )
                await db.commit()
                # Fall through to scripted path with a new run
                pipe_run = await start_run(
                    db, run_type="ingest", competitor_id=competitor_id, mode="live"
                )

        # Scripted live path — same Stage 1 collector + content gate as eval capture
        run_id = f"live_{competitor_id}_{pipe_run.id}"
        collector_out = await self._collector_stage(
            urls=urls,
            raw_texts=raw_texts,
            source_type=source_type,
            competitor_id=competitor_id,
            db=db,
            run_id=run_id,
        )
        await db.commit()

        if not collector_out.get("chunks"):
            msg = (
                "; ".join(collector_out.get("errors") or [])
                or "insufficient source content"
            )
            await finish_run(
                db, pipe_run, status="error", message=msg,
                sources_created=collector_out.get("sources_created", 0), export=False,
            )
            await db.commit()
            return {
                "status": "error",
                "sources_created": collector_out.get("sources_created", 0),
                "insights_extracted": 0,
                "themes_generated": 0,
                "message": msg,
                "pipeline_run_id": pipe_run.id,
                "mode": "live",
                "content_flagged": True,
            }

        ranked_chunks, focus_rank = self._apply_focus_rank(
            collector_out["chunks"], focus
        )
        collector_out["chunks"] = ranked_chunks

        cluster_out = await self._clusterer_stage(
            chunks=collector_out["chunks"],
            competitor_name=comp.name,
            run_id=run_id,
            focus=focus,
        )
        insight_objects, themes_created = await self._persist_insights_and_themes(
            db,
            competitor_id,
            collector_out["first_source_id"],
            cluster_out.get("insights") or [],
            cluster_out.get("themes") or [],
            (collector_out["chunks"][0]["source_url"] if collector_out["chunks"] else None),
        )
        content_flagged = bool(cluster_out.get("content_flagged"))
        errors = list(collector_out.get("errors") or [])
        if content_flagged:
            reason = cluster_out.get("content_flag_reason") or "insufficient source content"
            if "insufficient source content" not in reason.lower():
                reason = f"insufficient source content: {reason}"
            errors.append(reason)
            msg = reason
            status = "warning"
        else:
            msg = f"Pipeline complete. {'; '.join(errors)}" if errors else "Pipeline complete."
            status = "success"

        await finish_run(
            db, pipe_run, status=status, message=msg,
            sources_created=collector_out.get("sources_created", 0),
            insights_extracted=len(insight_objects),
            themes_generated=themes_created,
            summary={
                "content_flagged": content_flagged,
                "focus_rank": focus_rank,
                "focus_area": focus.get("focus_area"),
            },
        )
        await db.commit()

        return {
            "status": status,
            "sources_created": collector_out.get("sources_created", 0),
            "insights_extracted": len(insight_objects),
            "themes_generated": themes_created,
            "message": msg,
            "pipeline_run_id": pipe_run.id,
            "mode": "live",
            "content_flagged": content_flagged,
            "focus_rank": focus_rank,
        }

    # ── PDF Ingestion Pipeline ─────────────────────────────────
    async def ingest_pdf(
        self,
        db: AsyncSession,
        competitor_id: int,
        file_bytes: bytes,
        filename: str,
    ) -> Dict[str, Any]:
        """
        Extract text from a PDF, then run through insights → themes pipeline.
        """
        comp = await db.get(Competitor, competitor_id)
        if not comp:
            return {"status": "error", "message": f"Competitor {competitor_id} not found"}

        # Create source record
        source = Source(
            competitor_id=competitor_id,
            url=None,
            source_type="pdf",
            status="processing",
        )
        db.add(source)
        await db.flush()

        try:
            text, stype = self.collector.extract_pdf(file_bytes, filename)
            text = self.collector.redact_pii(text)
            source.raw_content = text[:10000]
            source.status = "done"
        except Exception as e:
            source.status = "failed"
            source.error_message = str(e)[:500]
            await db.commit()
            return {
                "status": "error",
                "sources_created": 0,
                "insights_extracted": 0,
                "themes_generated": 0,
                "message": f"PDF extraction failed: {str(e)[:300]}",
            }

        await db.commit()

        focus = self._resolve_and_persist_focus(comp)
        focus_context = _focus_prompt_context(comp.name, focus)

        chunks = self.collector.chunk_text(text)
        combined_text = "\n\n---\n\n".join(chunks[:10])

        raw_insights = await self.clusterer.extract_insights(
            [combined_text],
            f"pdf:{filename}",
            comp.name,
            focus_context=focus_context,
            focus=focus,
        )

        insight_objects = []
        for raw_ins in raw_insights:
            insight = Insight(
                source_id=source.id,
                competitor_id=competitor_id,
                text=raw_ins.get("text", ""),
                sentiment=raw_ins.get("sentiment", "neutral"),
                sentiment_score=raw_ins.get("sentiment_score", 0.0),
                persona=raw_ins.get("persona", "Unknown"),
                quote=raw_ins.get("quote", ""),
                confidence=raw_ins.get("confidence", 0.5),
                source_url=None,
            )
            db.add(insight)
            insight_objects.append(insight)

        await db.flush()

        raw_themes = await self.clusterer.cluster_into_themes(
            raw_insights,
            comp.name,
            focus_context=focus_context,
            focus=focus,
        )
        themes_created = 0
        for raw_theme in raw_themes:
            theme = Theme(
                competitor_id=competitor_id,
                name=raw_theme.get("name", "Unnamed Theme"),
                description=raw_theme.get("description", ""),
                sentiment=raw_theme.get("sentiment", "neutral"),
                severity_score=raw_theme.get("severity_score", 0.0),
                frequency=raw_theme.get("frequency", 1),
                recency_days=raw_theme.get("recency_days", 0),
                is_weakness=raw_theme.get("is_weakness", False),
                differentiation_move=raw_theme.get("differentiation_move", ""),
            )
            db.add(theme)
            await db.flush()
            indices = raw_theme.get("insight_indices", [])
            for idx in indices:
                if 0 <= idx < len(insight_objects):
                    link = ThemeInsight(theme_id=theme.id, insight_id=insight_objects[idx].id)
                    db.add(link)
            themes_created += 1

        await db.commit()

        return {
            "status": "success",
            "sources_created": 1,
            "insights_extracted": len(insight_objects),
            "themes_generated": themes_created,
            "message": f"PDF '{filename}' processed ({len(text)} chars, {len(chunks)} chunks).",
        }

    # ── Internet Research Pipeline ────────────────────────────
    async def research_and_ingest(
        self,
        db: AsyncSession,
        competitor_id: int,
        focus_area: Optional[str] = None,
        our_angle: Optional[str] = None,
        key_questions: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Auto-research a competitor: search the web, fetch top results,
        extract insights, cluster into themes.
        Uses name + sector + description + optional focus for URL discovery.
        """
        comp = await db.get(Competitor, competitor_id)
        if not comp:
            return {"status": "error", "message": f"Competitor {competitor_id} not found"}

        if USE_FIXTURES and not _rivaliq_replay_id():
            result = await self._ingest_from_fixture(db, competitor_id)
            result["message"] = f"[research/fixture] {result.get('message', '')}"
            return result

        focus = self._resolve_and_persist_focus(
            comp,
            focus_area=focus_area,
            our_angle=our_angle,
            key_questions=key_questions,
        )

        pipe_run = await start_run(
            db, run_type="research", competitor_id=competitor_id, mode="live"
        )

        # Step 1: Search the internet (pass full company context)
        try:
            search_results = await self.collector.research_competitor(
                comp.name,
                comp.sector or "",
                description=comp.description or "",
                focus_area=focus.get("focus_area") or "",
                our_angle=focus.get("our_angle") or "",
                key_questions=focus.get("key_questions") or [],
            )
        except Exception as e:
            msg = f"Web research failed: {str(e)[:300]}"
            await finish_run(db, pipe_run, status="error", message=msg, export=False)
            await db.commit()
            return {
                "status": "error",
                "sources_created": 0,
                "insights_extracted": 0,
                "themes_generated": 0,
                "message": msg,
                "pipeline_run_id": pipe_run.id,
            }

        if not search_results:
            msg = "No search results found for this competitor."
            await finish_run(db, pipe_run, status="warning", message=msg, export=False)
            await db.commit()
            return {
                "status": "warning",
                "sources_created": 0,
                "insights_extracted": 0,
                "themes_generated": 0,
                "message": msg,
                "pipeline_run_id": pipe_run.id,
            }

        # Step 2: Fetch top results
        fetched = await self.collector.fetch_research_results(search_results, max_fetch=5)

        all_chunks = []
        sources_created = 0
        errors = []

        for text, stype, url in fetched:
            source = Source(
                competitor_id=competitor_id,
                url=url,
                source_type=f"research_{stype}",
                status="processing",
            )
            db.add(source)
            await db.flush()

            try:
                text = self.collector.redact_pii(text)
                source.raw_content = text[:10000]
                source.status = "done"
                chunks = self.collector.chunk_text(text)
                all_chunks.extend([(chunk, url, source.id) for chunk in chunks])
                sources_created += 1
            except Exception as e:
                source.status = "failed"
                source.error_message = str(e)[:500]
                errors.append(f"{url}: {str(e)[:100]}")

        # Also include search snippets as lightweight sources
        snippet_texts = []
        for r in search_results:
            if r.get("snippet"):
                snippet_texts.append(f"[{r.get('title', '')}] ({r['url']}): {r['snippet']}")

        if snippet_texts:
            snippet_source = Source(
                competitor_id=competitor_id,
                source_type="research_snippets",
                status="done",
                raw_content="\n\n".join(snippet_texts)[:10000],
            )
            db.add(snippet_source)
            await db.flush()
            combined_snippets = "\n\n".join(snippet_texts)
            all_chunks.append((combined_snippets, "search_snippets", snippet_source.id))
            sources_created += 1

        await db.commit()

        if not all_chunks:
            msg = "; ".join(errors) if errors else "Could not fetch any research results."
            await finish_run(
                db, pipe_run, status="error" if errors else "warning",
                message=msg, sources_created=sources_created, export=False,
            )
            await db.commit()
            return {
                "status": "error" if errors else "warning",
                "sources_created": sources_created,
                "insights_extracted": 0,
                "themes_generated": 0,
                "message": msg,
                "pipeline_run_id": pipe_run.id,
            }

        # Step 3: Soft-rank by focus (dict chunks), then extract insights
        chunk_dicts = [
            {"text": text, "source_url": url, "source_id": sid}
            for text, url, sid in all_chunks
        ]
        ranked_chunks, focus_rank = self._apply_focus_rank(chunk_dicts, focus)
        chunk_texts = [c["text"] for c in ranked_chunks]
        source_ids = [c["source_id"] for c in ranked_chunks]
        combined_text = "\n\n---\n\n".join(chunk_texts[:10])
        focus_context = _focus_prompt_context(comp.name, focus)

        raw_insights = await self.clusterer.extract_insights(
            [combined_text],
            "internet_research",
            comp.name,
            focus_context=focus_context,
            focus=focus,
        )
        raw_themes = await self.clusterer.cluster_into_themes(
            raw_insights,
            comp.name,
            focus_context=focus_context,
            focus=focus,
        )
        insight_objects, themes_created = await self._persist_insights_and_themes(
            db, competitor_id, source_ids[0], raw_insights, raw_themes, "internet_research"
        )

        search_count = len(search_results)
        focus_label = focus.get("focus_area") or "general"
        msg = (
            f"Researched '{comp.name}' (focus: {focus_label}): {search_count} search results found, "
            f"{sources_created} sources fetched, "
            f"{len(insight_objects)} insights extracted."
            + (
                f" Focus-ranked {focus_rank.get('n_out', len(ranked_chunks))}/{focus_rank.get('n_in', 0)} chunks."
                if focus_rank.get("applied")
                else ""
            )
            + (f" Errors: {'; '.join(errors)}" if errors else "")
        )
        await finish_run(
            db, pipe_run, status="success", message=msg,
            sources_created=sources_created,
            insights_extracted=len(insight_objects),
            themes_generated=themes_created,
        )
        await db.commit()

        return {
            "status": "success",
            "sources_created": sources_created,
            "insights_extracted": len(insight_objects),
            "themes_generated": themes_created,
            "message": msg,
            "pipeline_run_id": pipe_run.id,
        }

    # ── Action + Artifact Generation ─────────────────────────
    async def create_action_with_artifact(
        self,
        db: AsyncSession,
        theme_id: int,
        competitor_id: int,
        action_type: str,
        title: Optional[str] = None,
        owner: Optional[str] = None,
        due_date: Optional[str] = None,
    ) -> Optional[ActionItem]:
        """Create an action and generate its artifact."""
        # Load theme with insights
        theme_result = await db.execute(
            select(Theme)
            .options(selectinload(Theme.insight_links).selectinload(ThemeInsight.insight))
            .where(Theme.id == theme_id)
        )
        theme = theme_result.scalar_one_or_none()
        if not theme:
            return None

        # Build theme dict and insights list
        theme_dict = {
            "name": theme.name,
            "description": theme.description,
            "sentiment": theme.sentiment,
            "severity_score": theme.severity_score,
            "frequency": theme.frequency,
            "is_weakness": theme.is_weakness,
        }

        insights_list = []
        for link in theme.insight_links:
            ins = link.insight
            evidence = []
            if getattr(ins, "evidence_json", None):
                try:
                    evidence = json.loads(ins.evidence_json)
                except (json.JSONDecodeError, TypeError):
                    evidence = []
            item = {
                "text": ins.text,
                "sentiment": ins.sentiment,
                "sentiment_score": ins.sentiment_score,
                "persona": ins.persona,
                "quote": ins.quote,
                "confidence": ins.confidence,
                "source_url": ins.source_url,
                "source_date": ins.source_date,
                "evidence": evidence,
                "chunk_ids": [
                    e.get("chunk_id") for e in evidence if isinstance(e, dict) and e.get("chunk_id")
                ],
            }
            insights_list.append(item)

        # Get competitor name + Stage 2 focus for writer context
        comp = await db.get(Competitor, competitor_id)
        comp_name = comp.name if comp else "Unknown"
        focus = focus_dict_from_competitor(comp) if comp else {}
        focus_context = _focus_prompt_context(comp_name, focus)

        # Auto-generate title if not provided
        if not title:
            type_labels = {
                "battlecard": "Battlecard Update",
                "messaging": "Messaging Draft",
                "roadmap": "Roadmap Ticket",
                "ignore": "Ignored",
            }
            title = f"{type_labels.get(action_type, action_type)}: {theme.name}"

        # Create action
        action = ActionItem(
            theme_id=theme_id,
            competitor_id=competitor_id,
            action_type=action_type,
            title=title,
            owner=owner,
            due_date=due_date,
            status="pending" if action_type != "ignore" else "done",
        )
        db.add(action)
        await db.flush()

        if action_type == "ignore":
            await db.commit()
            return action

        # Content gate: no confident artifact without grounded evidence
        has_evidence = any(
            (ins.get("evidence") or ins.get("quote")) for ins in insights_list
        )
        if not insights_list or not has_evidence:
            artifact = Artifact(
                action_id=action.id,
                content=(
                    f"# Flagged: insufficient grounded evidence\n\n"
                    f"Theme **{theme.name}** has no verbatim evidence quotes. "
                    f"Artifact generation skipped (content/citation gate)."
                ),
                artifact_type=action_type,
                citations="[]",
            )
            db.add(artifact)
            await db.flush()
            db.add(EvaluationScore(
                artifact_id=artifact.id,
                relevance=0.2, evidence_coverage=0.1, hallucination_risk=0.3,
                actionability=0.1, freshness=0.5, overall_score=0.2,
                flagged=True,
                flag_reason="No grounded evidence — content/citation gate",
            ))
            action.status = "flagged"
            await db.commit()
            return action

        eval_sess_peek = get_eval_session()
        pipe_run = await start_run(
            db,
            run_type="action",
            competitor_id=competitor_id,
            mode=(
                "replay" if eval_sess_peek.is_replay
                else "capture" if eval_sess_peek.capture
                else "fixture" if USE_FIXTURES
                else "live"
            ),
            fixture_id=(
                eval_sess_peek.run_id if eval_sess_peek.active
                else (FIXTURE_RUN_ID if USE_FIXTURES else None)
            ),
        )

        if USE_FIXTURES and not _rivaliq_replay_id() and not eval_sess_peek.capture:
            from fixtures.loader import load_fixture_run
            try:
                data = load_fixture_run()
                art = data.get("artifact") or {}
                artifact_result = {
                    "content": art.get("content") or f"# Fixture {action_type}\n\n{theme.name}",
                    "citations": json.dumps(art.get("citations") or []),
                }
                eval_result = art.get("evaluation") or {
                    "relevance": 0.8, "evidence_coverage": 0.8,
                    "hallucination_risk": 0.8, "actionability": 0.8,
                    "freshness": 0.8, "overall_score": 0.8,
                    "flagged": False, "flag_reason": None,
                }
            except Exception:
                artifact_result = {
                    "content": f"# Fixture {action_type}\n\nTheme: {theme.name}",
                    "citations": "[]",
                }
                eval_result = {
                    "relevance": 0.7, "evidence_coverage": 0.7,
                    "hallucination_risk": 0.7, "actionability": 0.7,
                    "freshness": 0.7, "overall_score": 0.7,
                    "flagged": False, "flag_reason": None,
                }
        else:
            eval_sess = get_eval_session()

            # Restore stable IDs from captured insights.json when available
            if eval_sess.active:
                try:
                    from evals_capture import store as eval_store
                    if eval_store.stage_exists(eval_sess.run_id, "insights"):
                        saved = eval_store.load_stage(eval_sess.run_id, "insights")
                        by_text = {
                            (i.get("text") or "")[:120]: i
                            for i in (saved.get("insights") or [])
                        }
                        for ins in insights_list:
                            match = by_text.get((ins.get("text") or "")[:120])
                            if match:
                                ins["insight_id"] = match.get("insight_id")
                                ins["chunk_ids"] = list(match.get("chunk_ids") or [])
                                ins["theme_id"] = match.get("theme_id")
                except Exception as e:
                    logger.warning(f"Could not restore insight IDs from fixture: {e}")

            for i, ins in enumerate(insights_list):
                if not ins.get("insight_id"):
                    ins["insight_id"] = f"ins_live_{theme_id}_{i:04d}"
                ins.setdefault("chunk_ids", [])
                ins.setdefault("theme_id", None)

            # Continue same capture run if ingest just captured; else new session from env
            if eval_sess.capture or eval_sess.is_replay:
                async def _write():
                    return await self.writer.generate_artifact(
                        action_type,
                        theme_dict,
                        insights_list,
                        comp_name,
                        focus_context=focus_context,
                    )

                artifact_result = await eval_sess.run_stage("artifact", _write)

                # Normalize: capture stores a richer artifact blob
                if isinstance(artifact_result, dict) and "content" in artifact_result:
                    if "citations" not in artifact_result:
                        artifact_result["citations"] = "[]"
                else:
                    artifact_result = {"content": str(artifact_result), "citations": "[]"}

                async def _eval():
                    return await self.evaluator.evaluate_artifact(
                        artifact_result["content"],
                        action_type,
                        theme_dict,
                        insights_list,
                        artifact_result["citations"]
                        if isinstance(artifact_result["citations"], str)
                        else json.dumps(artifact_result["citations"]),
                    )

                eval_result = await eval_sess.run_stage("scores", _eval)

                if eval_sess.capture:
                    # Re-save artifact with type/theme metadata for reviewers
                    from evals_capture import store as eval_store
                    cites = artifact_result["citations"]
                    if isinstance(cites, str):
                        try:
                            cites = json.loads(cites)
                        except json.JSONDecodeError:
                            cites = []
                    eval_store.save_stage(eval_sess.run_id, "artifact", {
                        "artifact_type": action_type,
                        "theme_name": theme.name,
                        "theme_id": theme_dict.get("theme_id") or getattr(theme, "id", None),
                        "content": artifact_result["content"],
                        "citations": cites,
                    })
            else:
                artifact_result = await self.writer.generate_artifact(
                    action_type,
                    theme_dict,
                    insights_list,
                    comp_name,
                    focus_context=focus_context,
                )
                eval_result = await self.evaluator.evaluate_artifact(
                    artifact_result["content"],
                    action_type,
                    theme_dict,
                    insights_list,
                    artifact_result["citations"],
                )

        artifact = Artifact(
            action_id=action.id,
            content=artifact_result["content"],
            artifact_type=action_type,
            citations=artifact_result["citations"]
            if isinstance(artifact_result["citations"], str)
            else json.dumps(artifact_result["citations"]),
        )
        db.add(artifact)
        await db.flush()

        evaluation = EvaluationScore(
            artifact_id=artifact.id,
            relevance=eval_result["relevance"],
            evidence_coverage=eval_result["evidence_coverage"],
            hallucination_risk=eval_result["hallucination_risk"],
            actionability=eval_result["actionability"],
            freshness=eval_result["freshness"],
            overall_score=eval_result["overall_score"],
            flagged=eval_result["flagged"],
            flag_reason=eval_result.get("flag_reason"),
        )
        db.add(evaluation)

        if eval_result["flagged"]:
            action.status = "flagged"

        await finish_run(
            db, pipe_run, status="success",
            message=f"Action {action_type} generated for theme '{theme.name}'",
            summary={"action_id": action.id, "flagged": eval_result["flagged"]},
        )
        await db.commit()
        return action

    # ── Report Generation ────────────────────────────────────
    async def generate_report(
        self, db: AsyncSession, competitor_id: int
    ) -> Optional[str]:
        """Generate a competitive snapshot report for a competitor."""
        comp = await db.get(Competitor, competitor_id)
        if not comp:
            return None

        pipe_run = await start_run(
            db,
            run_type="report",
            competitor_id=competitor_id,
            mode="fixture" if USE_FIXTURES else "live",
            fixture_id=FIXTURE_RUN_ID if USE_FIXTURES else None,
        )

        if USE_FIXTURES:
            from fixtures.loader import load_fixture_run
            try:
                data = load_fixture_run()
                report_content = json.dumps(data.get("report") or {"title": f"Snapshot: {comp.name}"})
            except Exception:
                report_content = json.dumps({
                    "title": f"Snapshot: {comp.name}",
                    "swot": {"strengths": [], "weaknesses": [], "opportunities": [], "threats": []},
                    "positioning_angle": "Fixture mode",
                    "top_weaknesses": [],
                    "recommended_actions": [],
                    "evidence_count": 0,
                    "theme_count": 0,
                    "avg_confidence": 0,
                })
            await finish_run(db, pipe_run, status="success", message="Fixture report", export=False)
            await db.commit()
            return report_content

        # Load themes
        themes_result = await db.execute(
            select(Theme).where(Theme.competitor_id == competitor_id)
        )
        themes = themes_result.scalars().all()

        # Load insights
        insights_result = await db.execute(
            select(Insight).where(Insight.competitor_id == competitor_id)
        )
        insights = insights_result.scalars().all()

        themes_list = [
            {
                "name": t.name,
                "description": t.description,
                "sentiment": t.sentiment,
                "severity_score": t.severity_score,
                "frequency": t.frequency,
                "is_weakness": t.is_weakness,
                "differentiation_move": t.differentiation_move,
            }
            for t in themes
        ]

        insights_list = [
            {
                "text": i.text,
                "sentiment": i.sentiment,
                "sentiment_score": i.sentiment_score,
                "persona": i.persona,
                "quote": i.quote,
                "confidence": i.confidence,
            }
            for i in insights
        ]

        focus = focus_dict_from_competitor(comp)
        focus_context = _focus_prompt_context(comp.name, focus)
        report_content = await self.writer.generate_snapshot_report(
            comp.name, themes_list, insights_list, focus_context=focus_context
        )
        await finish_run(
            db, pipe_run, status="success",
            message=f"Report generated for {comp.name}",
            themes_generated=len(themes_list),
            insights_extracted=len(insights_list),
        )
        await db.commit()
        return report_content
