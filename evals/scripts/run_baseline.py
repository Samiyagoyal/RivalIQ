#!/usr/bin/env python3
"""
Groundedness baseline / after metrics over all eval fixtures.

Writes a JSON report with:
  - claim-level groundedness judge pass rate
  - % insights citing all chunks or >3 chunks
  - % insights whose quote is found verbatim (normalized) in a cited chunk
  - % runs with thin/empty content (Level-1 thin gate)

Examples:
  PYTHONPATH=backend:evals/tests python evals/scripts/run_baseline.py
  PYTHONPATH=backend:evals/tests python evals/scripts/run_baseline.py \\
      --out evals/results/after_groundedness.json --claim-limit 15
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

EVALS = Path(__file__).resolve().parents[1]
REPO = EVALS.parent
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(EVALS / "tests"))
sys.path.insert(0, str(EVALS))

from checks import (  # noqa: E402
    check_quote_in_cited_chunks,
    check_thin_content_no_confident_artifact,
    load_run,
    _quote_supported_by_text,
    SEVERELY_THIN_CHARS,
    total_chunk_chars,
)
from judges.runner import run_groundedness  # noqa: E402

# Product gates (same logic as backend) — used for after_* comparison without re-scrape
sys.path.insert(0, str(REPO / "backend"))
from agents.content_gate import assess_content, apply_thin_input_caps  # noqa: E402
from agents.citation_validator import validate_insights  # noqa: E402


def apply_product_gates(data: dict) -> dict:
    """
    In-memory transform mirroring product content + citation + thin-input caps.
    Used to produce after_* metrics on historical fixtures.
    """
    out = dict(data)
    gate = assess_content(data["chunks"])
    usable = gate["usable_chunks"]
    out["chunks"] = usable

    insights, _stats = validate_insights(
        list(data.get("insights") or []), usable, drop_empty=True
    )
    # Cap over-broad: keep at most 3 chunk_ids that contain the quote
    by_id = {c.get("chunk_id"): c for c in usable if c.get("chunk_id")}
    cleaned = []
    for ins in insights:
        cids = []
        quote = (ins.get("quote") or "").strip()
        for cid in (ins.get("chunk_ids") or [])[:]:
            ch = by_id.get(cid)
            if not ch:
                continue
            if quote and _quote_supported_by_text(quote, ch.get("text") or ""):
                cids.append(cid)
            elif not quote:
                cids.append(cid)
            if len(cids) >= 3:
                break
        ins = dict(ins)
        ins["chunk_ids"] = cids
        if cids or (ins.get("evidence")):
            cleaned.append(ins)

    chars = total_chunk_chars(out) if usable else 0
    themes = list(data.get("themes") or [])
    cleaned, themes, cap_stats = apply_thin_input_caps(cleaned, themes, chars)
    out["insights"] = cleaned
    out["themes"] = themes
    out["thin_input_caps"] = cap_stats

    # Thin content → no confident long artifact
    art = dict(out.get("artifact") or {})
    content = art.get("content") or ""
    if isinstance(content, dict):
        content = json.dumps(content)
    if (not usable) or chars < SEVERELY_THIN_CHARS:
        art["content"] = (
            "# Flagged: insufficient grounded evidence\n\n"
            "Artifact generation skipped (content gate)."
        )
        art["citations"] = []
        art["flagged"] = True
    out["artifact"] = art
    out["content_gate"] = gate
    return out


def _fixture_dirs(fixtures: Path) -> list[Path]:
    return sorted(
        d for d in fixtures.iterdir()
        if d.is_dir() and (d / "meta.json").exists()
    )


def _insight_overbroad_stats(data: dict) -> dict[str, Any]:
    """
    Count insights that cite all chunks OR >3 chunk_ids.
    Aligned with Level-1: only meaningful when n_chunks >= 3.
    """
    n_chunks = len(data["chunks"])
    insights = data["insights"] or []
    n = len(insights)
    overbroad = 0
    if n_chunks >= 3:
        for ins in insights:
            cids = ins.get("chunk_ids") or []
            if not cids:
                continue
            cites_all = len(cids) >= n_chunks
            cites_many = len(cids) > 3
            if cites_all or cites_many:
                overbroad += 1
    return {
        "n_insights": n,
        "n_overbroad": overbroad,
        "pct_overbroad": round(overbroad / n, 3) if n else 0.0,
        "n_chunks": n_chunks,
    }


def _quote_verbatim_stats(data: dict) -> dict[str, Any]:
    """
    Among insights with a usable quote + chunk_ids, fraction where quote
    appears in at least one cited chunk (normalized).
    """
    by_id = {c.get("chunk_id"): c for c in data["chunks"] if c.get("chunk_id")}
    checked = 0
    found = 0
    for ins in data["insights"] or []:
        quote = (ins.get("quote") or "").strip()
        if len(quote) < 12:
            continue
        cids = ins.get("chunk_ids") or []
        if not cids:
            continue
        checked += 1
        ok = False
        for cid in cids:
            ch = by_id.get(cid)
            if ch and _quote_supported_by_text(quote, ch.get("text") or ""):
                ok = True
                break
        if ok:
            found += 1
    return {
        "n_with_quote_and_cites": checked,
        "n_quote_in_chunk": found,
        "pct_quote_in_chunk": round(found / checked, 3) if checked else None,
        "quote_violations": len(check_quote_in_cited_chunks(data)),
    }


def _thin_run_flag(data: dict) -> dict[str, Any]:
    violations = check_thin_content_no_confident_artifact(data)
    return {
        "thin_content_gate_fail": bool(violations),
        "thin_violations": violations,
    }


def _deterministic_metrics(data: dict) -> dict[str, Any]:
    return {
        **_insight_overbroad_stats(data),
        **_quote_verbatim_stats(data),
        **_thin_run_flag(data),
        "n_chunks": len(data["chunks"]),
        "n_themes": len(data["themes"]),
    }


async def _groundedness_for_run(
    data: dict, claim_limit: Optional[int]
) -> dict[str, Any]:
    try:
        out = await run_groundedness(data, limit=claim_limit)
        s = out["summary"]
        return {
            "ok": True,
            "n_claims": s["n_claims"],
            "n_pass": s["n_pass"],
            "pass_rate": s["pass_rate"],
            "failing_count": len(s.get("failing") or []),
        }
    except Exception as e:
        return {
            "ok": False,
            "error": str(e)[:400],
            "n_claims": 0,
            "n_pass": 0,
            "pass_rate": None,
            "failing_count": 0,
        }


async def build_report(
    run_dirs: list[Path],
    claim_limit: Optional[int],
    skip_judge: bool,
    apply_gates: bool = False,
) -> dict[str, Any]:
    per_run: list[dict[str, Any]] = []
    for d in run_dirs:
        data = load_run(d)
        if apply_gates:
            data = apply_product_gates(data)
        row: dict[str, Any] = {
            "run_id": data["run_id"],
            "deterministic": _deterministic_metrics(data),
            "gates_applied": apply_gates,
        }
        if skip_judge:
            row["groundedness"] = {"ok": False, "skipped": True, "pass_rate": None}
        else:
            print(f"  groundedness judge: {data['run_id']} …")
            row["groundedness"] = await _groundedness_for_run(data, claim_limit)
        per_run.append(row)
        det = row["deterministic"]
        g = row["groundedness"]
        print(
            f"  {data['run_id']}: overbroad={det['pct_overbroad']} "
            f"quote_in_chunk={det['pct_quote_in_chunk']} "
            f"thin={det['thin_content_gate_fail']} "
            f"groundedness_pass={g.get('pass_rate')}"
        )

    n_runs = len(per_run) or 1
    # Aggregates
    sum_ins = sum(r["deterministic"]["n_insights"] for r in per_run)
    sum_over = sum(r["deterministic"]["n_overbroad"] for r in per_run)
    quote_checked = sum(
        r["deterministic"]["n_with_quote_and_cites"] for r in per_run
    )
    quote_ok = sum(r["deterministic"]["n_quote_in_chunk"] for r in per_run)
    thin_runs = sum(
        1 for r in per_run if r["deterministic"]["thin_content_gate_fail"]
    )
    g_ok = [r for r in per_run if r["groundedness"].get("ok")]
    g_claims = sum(r["groundedness"].get("n_claims") or 0 for r in g_ok)
    g_pass = sum(r["groundedness"].get("n_pass") or 0 for r in g_ok)

    aggregates = {
        "n_runs": len(per_run),
        "groundedness_claim_pass_rate": (
            round(g_pass / g_claims, 3) if g_claims else None
        ),
        "groundedness_n_claims": g_claims,
        "groundedness_n_pass": g_pass,
        "groundedness_runs_ok": len(g_ok),
        "pct_insights_overbroad_cites": (
            round(sum_over / sum_ins, 3) if sum_ins else 0.0
        ),
        "n_insights": sum_ins,
        "n_overbroad_insights": sum_over,
        "pct_quotes_found_in_cited_chunk": (
            round(quote_ok / quote_checked, 3) if quote_checked else None
        ),
        "n_quotes_checked": quote_checked,
        "n_quotes_found": quote_ok,
        "pct_runs_thin_content_gate_fail": round(thin_runs / n_runs, 3),
        "n_runs_thin_content_gate_fail": thin_runs,
    }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "claim_limit": claim_limit,
        "skip_judge": skip_judge,
        "aggregates": aggregates,
        "runs": per_run,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Groundedness baseline metrics")
    p.add_argument(
        "--out",
        type=Path,
        default=EVALS / "results" / "baseline_groundedness.json",
    )
    p.add_argument("--claim-limit", type=int, default=20)
    p.add_argument(
        "--skip-judge",
        action="store_true",
        help="Only deterministic metrics (no LLM groundedness calls)",
    )
    p.add_argument(
        "--apply-product-gates",
        action="store_true",
        help="Apply content + citation validators in-memory (after_* comparison)",
    )
    p.add_argument("--run-id", action="append", default=[])
    args = p.parse_args()

    fixtures = EVALS / "fixtures"
    if args.run_id:
        run_dirs = []
        for rid in args.run_id:
            d = fixtures / rid
            if not (d / "meta.json").exists():
                raise SystemExit(f"Missing fixture: {d}")
            run_dirs.append(d)
    else:
        run_dirs = _fixture_dirs(fixtures)

    print(
        f"{'After' if args.apply_product_gates else 'Baseline'} over "
        f"{len(run_dirs)} fixtures → {args.out}"
    )
    report = asyncio.run(
        build_report(
            run_dirs,
            args.claim_limit,
            args.skip_judge,
            apply_gates=args.apply_product_gates,
        )
    )
    report["apply_product_gates"] = args.apply_product_gates
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    agg = report["aggregates"]
    print("\n=== aggregates ===")
    for k, v in agg.items():
        print(f"  {k}: {v}")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
