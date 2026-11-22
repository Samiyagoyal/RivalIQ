#!/usr/bin/env python3
"""
Replay a captured fixture with zero scrape/LLM calls.

Verifies stage files load and (optionally) re-runs orchestrator ingest+action
against SQLite so product tables get the same outputs.

  cd backend
  RIVALIQ_REPLAY=demo_acme_v1 PYTHONPATH=. python ../evals/scripts/replay_run.py

  # Stage-boundary only (no DB):
  PYTHONPATH=. python ../evals/scripts/replay_run.py --run-id demo_acme_v1 --stages-only
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))


def stages_only(run_id: str) -> None:
    from evals_capture import store
    from evals_capture.paths import STAGE_FILES, fixture_dir

    root = fixture_dir(run_id)
    print(f"Fixture: {root}")
    for stage, filename in STAGE_FILES.items():
        path = root / filename
        if not path.is_file():
            print(f"  MISSING {filename}")
            continue
        data = store.load_stage(run_id, stage)
        if stage == "chunks":
            n = len(data.get("chunks") or [])
            print(f"  {filename}: {n} chunks")
        elif stage == "insights":
            print(
                f"  {filename}: {len(data.get('insights') or [])} insights, "
                f"{len(data.get('themes') or [])} themes"
            )
        elif stage == "artifact":
            cites = data.get("citations") or []
            has_ids = all(c.get("insight_id") for c in cites) if cites else False
            print(f"  {filename}: {len(cites)} citations, insight_ids={'yes' if has_ids else 'NO'}")
        elif stage == "scores":
            print(f"  {filename}: overall={data.get('overall_score')} flagged={data.get('flagged')}")
        else:
            print(f"  {filename}: ok ({len(json.dumps(data))} bytes)")


async def replay_pipeline(run_id: str) -> None:
    os.environ["RIVALIQ_REPLAY"] = run_id
    os.environ["RIVALIQ_CAPTURE"] = "0"
    os.environ["USE_TOOL_AGENT"] = "0"
    os.environ["USE_FIXTURES"] = "0"

    # Re-import config-backed session after env set
    from evals_capture.session import reset_eval_session
    reset_eval_session()

    from database import init_db, async_session
    from models import Competitor, Theme
    from sqlalchemy import select
    from agents.orchestrator import get_orchestrator
    from evals_capture import store

    await init_db()
    inp = store.load_stage(run_id, "input")
    meta = store.load_meta(run_id)
    comp_meta = (inp.get("competitor") or meta.get("competitor") or {})
    name = comp_meta.get("name") or f"Replay {run_id}"

    async with async_session() as db:
        existing = (
            await db.execute(select(Competitor).where(Competitor.name == name))
        ).scalar_one_or_none()
        if existing:
            competitor_id = existing.id
        else:
            c = Competitor(
                name=name,
                url=comp_meta.get("url"),
                sector=comp_meta.get("sector"),
                description=comp_meta.get("description"),
            )
            db.add(c)
            await db.flush()
            competitor_id = c.id
            await db.commit()

        orch = get_orchestrator()
        result = await orch.ingest_sources(
            db,
            competitor_id,
            urls=inp.get("urls") or [],
            raw_texts=inp.get("raw_texts") or [],
            source_type=inp.get("source_type") or "manual",
        )
        print("ingest:", result)

        if store.stage_exists(run_id, "artifact"):
            theme = (
                await db.execute(
                    select(Theme)
                    .where(Theme.competitor_id == competitor_id)
                    .order_by(Theme.severity_score.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if theme:
                art = store.load_stage(run_id, "artifact")
                action = await orch.create_action_with_artifact(
                    db,
                    theme_id=theme.id,
                    competitor_id=competitor_id,
                    action_type=art.get("artifact_type") or "battlecard",
                )
                print(f"action replayed: id={getattr(action, 'id', None)}")

    print("Replay complete — no live scrape/LLM if all stage files were present.")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--run-id", default=os.getenv("RIVALIQ_REPLAY") or "demo_acme_v1")
    p.add_argument("--stages-only", action="store_true")
    args = p.parse_args()
    os.environ.setdefault("RIVALIQ_REPLAY", args.run_id)

    if args.stages_only:
        stages_only(args.run_id)
    else:
        stages_only(args.run_id)
        asyncio.run(replay_pipeline(args.run_id))


if __name__ == "__main__":
    main()
