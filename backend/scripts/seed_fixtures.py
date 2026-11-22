#!/usr/bin/env python3
"""
Seed SQLite from golden fixtures (no API credits).

Usage (from backend/):
  uv run python scripts/seed_fixtures.py
  uv run python scripts/seed_fixtures.py --fixture acme_saas_v1
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


async def main(fixture_id: str) -> None:
    from database import init_db, async_session
    from models import Competitor
    from fixtures.loader import load_fixture_run
    from agents.orchestrator import get_orchestrator
    from sqlalchemy import select
    import config as cfg

    await init_db()
    data = load_fixture_run(fixture_id)
    manifest = data.get("manifest") or {}
    meta = manifest.get("competitor") or {}
    name = meta.get("name") or f"Fixture {fixture_id}"

    async with async_session() as db:
        existing = (
            await db.execute(select(Competitor).where(Competitor.name == name))
        ).scalar_one_or_none()
        if existing:
            competitor_id = existing.id
            print(f"Reusing competitor id={competitor_id} name={name}")
        else:
            comp = Competitor(
                name=name,
                url=meta.get("url"),
                sector=meta.get("sector"),
                description=meta.get("description"),
            )
            db.add(comp)
            await db.flush()
            competitor_id = comp.id
            print(f"Created competitor id={competitor_id} name={name}")

        prev = cfg.FIXTURE_RUN_ID
        cfg.FIXTURE_RUN_ID = fixture_id
        try:
            orch = get_orchestrator()
            result = await orch._ingest_from_fixture(db, competitor_id, run_id=fixture_id)
        finally:
            cfg.FIXTURE_RUN_ID = prev

        print(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", default="acme_saas_v1")
    args = parser.parse_args()
    asyncio.run(main(args.fixture))
