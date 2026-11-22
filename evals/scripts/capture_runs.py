#!/usr/bin/env python3
"""
Capture live RivalIQ pipeline runs into evals/fixtures/<run_id>/.

Uses the same orchestrator entry points as the app:
  - URLs / text  → orch.ingest_sources
  - PDFs         → collector.extract_pdf (same as orch.ingest_pdf), then ingest_sources
                   so one capture run can mix URLs + PDFs
  - battlecard / messaging / roadmap → orch.create_action_with_artifact
  - swot         → orch.generate_report (same as POST /api/reports)

Examples:
  cd backend
  RIVALIQ_CAPTURE=1 RIVALIQ_RUN_ID=run_13 PYTHONPATH=. python ../evals/scripts/capture_runs.py \\
    --competitor Salesforce --text-file ../evals/fixtures/salesforce_incident_input.txt \\
    --pdf /path/a.pdf --pdf /path/b.pdf --action-type swot
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

os.environ.setdefault("RIVALIQ_CAPTURE", "1")
os.environ["USE_TOOL_AGENT"] = "0"
os.environ["USE_FIXTURES"] = "0"

_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)


def _parse_text_file(path: Path) -> tuple[list[str], list[str]]:
    urls: list[str] = []
    other_lines: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _URL_RE.match(stripped):
            urls.append(stripped.rstrip(".,);]"))
        else:
            other_lines.append(line)
    raw: list[str] = []
    body = "\n".join(other_lines).strip()
    if body:
        raw.append(body)
    return urls, raw


def _pdf_texts_via_collector(pdf_paths: list[str]) -> list[str]:
    """Same extract_pdf + redact_pii path as Orchestrator.ingest_pdf."""
    from agents.collector import CollectorAgent

    collector = CollectorAgent()
    out: list[str] = []
    for p in pdf_paths:
        path = Path(p).expanduser().resolve()
        if not path.is_file():
            raise SystemExit(f"PDF not found: {path}")
        text, _stype = collector.extract_pdf(path.read_bytes(), filename=path.name)
        text = collector.redact_pii(text)
        if not text or len(text.strip()) < 50:
            raise SystemExit(f"No meaningful text extracted from PDF: {path}")
        out.append(f"[PDF: {path.name}]\n{text}")
        print(f"pdf: extracted {len(text)} chars from {path.name} (collector.extract_pdf)")
    return out


async def _capture_swot_report(orch, db, competitor_id: int, run_id: str) -> None:
    """App report path: orch.generate_report → save as artifact.json (+ light scores)."""
    from evals_capture import store as eval_store
    from evals_capture.session import get_eval_session

    content = await orch.generate_report(db, competitor_id)
    if not content:
        print("SWOT/report generation returned empty")
        return

    try:
        parsed = json.loads(content) if isinstance(content, str) else content
    except json.JSONDecodeError:
        parsed = {"raw": content}

    swot = parsed.get("swot") if isinstance(parsed, dict) else None
    eval_store.save_stage(run_id, "artifact", {
        "artifact_type": "swot",
        "theme_name": None,
        "theme_id": None,
        "content": content if isinstance(content, str) else json.dumps(content),
        "report": parsed,
        "swot": swot,
        "citations": [],
    })

    # Reports don't go through EvaluatorAgent in the app; record a placeholder scores file
    # so fixture schema stays consistent for review tooling.
    eval_store.save_stage(run_id, "scores", {
        "relevance": None,
        "evidence_coverage": None,
        "hallucination_risk": None,
        "actionability": None,
        "freshness": None,
        "flag_reason": "report/swot path — runtime Evaluator not applied (same as app Reports)",
        "overall_score": None,
        "flagged": False,
        "source": "generate_report",
    })

    sess = get_eval_session()
    print(f"report/swot captured under evals/fixtures/{sess.run_id or run_id}/")
    if isinstance(swot, dict):
        for k in ("strengths", "weaknesses", "opportunities", "threats"):
            print(f"  swot.{k}: {len(swot.get(k) or [])} items")


async def run_one(args: argparse.Namespace) -> None:
    from database import init_db, async_session
    from models import Competitor, Theme
    from sqlalchemy import select
    from agents.orchestrator import get_orchestrator
    from evals_capture.session import reset_eval_session, get_eval_session
    from evals_capture.paths import fixture_dir

    await init_db()
    reset_eval_session()

    raw_texts: list[str] = []
    urls = list(args.url or [])

    if args.text:
        t = args.text.strip()
        if _URL_RE.match(t):
            urls.append(t)
        else:
            raw_texts.append(args.text)

    if args.text_file:
        file_urls, file_raw = _parse_text_file(Path(args.text_file))
        urls.extend(file_urls)
        raw_texts.extend(file_raw)

    if args.pdf:
        # Same PDF text extraction as app upload-pdf → ingest_pdf
        raw_texts.extend(_pdf_texts_via_collector(list(args.pdf)))

    seen = set()
    urls = [u for u in urls if not (u in seen or seen.add(u))]

    if not urls and not raw_texts:
        raise SystemExit("Provide --url and/or --text / --text-file / --pdf")

    if args.run_id:
        os.environ["RIVALIQ_RUN_ID"] = args.run_id

    async with async_session() as db:
        existing = (
            await db.execute(select(Competitor).where(Competitor.name == args.competitor))
        ).scalar_one_or_none()
        if existing:
            competitor_id = existing.id
        else:
            comp = Competitor(
                name=args.competitor,
                url=args.competitor_url,
                sector=args.sector,
                description=args.description,
            )
            db.add(comp)
            await db.flush()
            competitor_id = comp.id
            await db.commit()

        orch = get_orchestrator()
        result = await orch.ingest_sources(
            db,
            competitor_id,
            urls=urls,
            raw_texts=raw_texts,
            source_type=args.source_type,
        )
        print("ingest:", result)

        sess = get_eval_session()
        run_id = result.get("eval_run_id") or sess.run_id
        print(f"eval_run_id={run_id} → {fixture_dir(run_id)}")

        if not args.action_type or args.action_type == "none":
            return

        if args.action_type == "swot":
            await _capture_swot_report(orch, db, competitor_id, run_id)
            return

        # Same as Themes UI → POST /actions
        theme = (
            await db.execute(
                select(Theme)
                .where(Theme.competitor_id == competitor_id)
                .order_by(Theme.severity_score.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if not theme:
            print("No themes to write artifact for.")
            return
        action = await orch.create_action_with_artifact(
            db,
            theme_id=theme.id,
            competitor_id=competitor_id,
            action_type=args.action_type,
        )
        print(
            f"action: id={getattr(action, 'id', None)} "
            f"type={args.action_type} theme={theme.name!r}"
        )
        print(f"artifact+scores captured under evals/fixtures/{run_id}/")


def main() -> None:
    p = argparse.ArgumentParser(description="Capture RivalIQ pipeline fixtures")
    p.add_argument("--competitor", required=True)
    p.add_argument("--competitor-url", default=None)
    p.add_argument("--sector", default=None)
    p.add_argument("--description", default=None)
    p.add_argument("--url", action="append", default=[])
    p.add_argument("--text", default=None)
    p.add_argument("--text-file", default=None)
    p.add_argument(
        "--pdf", action="append", default=[],
        help="Local PDF(s); extracted via collector.extract_pdf (same as app upload-pdf)",
    )
    p.add_argument("--source-type", default="manual")
    p.add_argument(
        "--action-type", default="battlecard",
        choices=["battlecard", "messaging", "roadmap", "swot", "none"],
        help="swot uses orch.generate_report (Reports UI); others use create_action_with_artifact",
    )
    p.add_argument("--run-id", default=None, help="Sets RIVALIQ_RUN_ID")
    args = p.parse_args()
    asyncio.run(run_one(args))


if __name__ == "__main__":
    main()
