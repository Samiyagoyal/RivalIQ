#!/usr/bin/env python3
"""
Phase 3 — judge alignment helper.

1) Export claims/themes with judge verdicts for human labeling
2) Score precision/recall of judge FAIL vs human FAIL after you fill human columns

Export:
  PYTHONPATH=backend:evals/tests python evals/scripts/align_judge.py export \\
      --run-id run_03 --judge groundedness --out evals/labels/align_groundedness.csv

After filling human_verdict (PASS|FAIL) without looking at judge_verdict first:
  PYTHONPATH=backend:evals/tests python evals/scripts/align_judge.py score \\
      --csv evals/labels/align_groundedness.csv
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import sys
from pathlib import Path

EVALS = Path(__file__).resolve().parents[1]
REPO = EVALS.parent
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(EVALS / "tests"))
sys.path.insert(0, str(EVALS))

from judges.runner import (  # noqa: E402
    run_actionability,
    run_groundedness,
    run_specificity,
)
from checks import load_run as _load  # noqa: E402


async def _export(args: argparse.Namespace) -> None:
    fixtures = EVALS / "fixtures"
    rows = []
    for rid in args.run_id:
        data = _load(fixtures / rid)
        if args.judge == "groundedness":
            out = await run_groundedness(data, limit=args.claim_limit)
            for r in out["results"]:
                rows.append({
                    "run_id": rid,
                    "unit_id": r["pair_id"],
                    "unit_type": "claim",
                    "text": r["claim"][:500],
                    "judge_verdict": r["verdict"],
                    "judge_critique": r["critique"],
                    "human_verdict": "",
                    "human_critique": "",
                })
        elif args.judge == "specificity":
            out = await run_specificity(data)
            for r in out["results"]:
                rows.append({
                    "run_id": rid,
                    "unit_id": r.get("theme_id") or r.get("theme_name"),
                    "unit_type": "theme",
                    "text": r.get("theme_name") or "",
                    "judge_verdict": r["verdict"],
                    "judge_critique": r["critique"],
                    "human_verdict": "",
                    "human_critique": "",
                })
        elif args.judge == "actionability":
            out = await run_actionability(data)
            for r in out.get("results") or []:
                rows.append({
                    "run_id": rid,
                    "unit_id": r.get("unit_id") or "artifact",
                    "unit_type": r.get("unit_type") or "artifact",
                    "text": (r.get("text") or "")[:500],
                    "judge_verdict": r["verdict"],
                    "judge_critique": r["critique"],
                    "human_verdict": "",
                    "human_critique": "",
                })
        else:
            raise SystemExit(f"Unknown judge {args.judge}")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "run_id", "unit_id", "unit_type", "text",
        "judge_verdict", "judge_critique", "human_verdict", "human_critique",
    ]
    with args.out.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} rows → {args.out}")
    print("Fill human_verdict (PASS|FAIL) before looking at judge_verdict, then run `score`.")


def _score(args: argparse.Namespace) -> None:
    rows = list(csv.DictReader(args.csv.open(encoding="utf-8")))
    labeled = [r for r in rows if (r.get("human_verdict") or "").strip().upper() in ("PASS", "FAIL")]
    if not labeled:
        raise SystemExit("No rows with human_verdict PASS/FAIL yet")

    # Confusion on FAIL class (positive = FAIL)
    tp = fp = tn = fn = 0
    disagreements = []
    for r in labeled:
        h = r["human_verdict"].strip().upper()
        j = (r.get("judge_verdict") or "").strip().upper()
        if h == "FAIL" and j == "FAIL":
            tp += 1
        elif h == "PASS" and j == "FAIL":
            fp += 1
            disagreements.append(r)
        elif h == "PASS" and j == "PASS":
            tn += 1
        elif h == "FAIL" and j == "PASS":
            fn += 1
            disagreements.append(r)

    n_fail = tp + fn
    n_pass = tn + fp
    # TPR = judge catches human FAILs; TNR = judge passes human PASSes
    tpr = tp / n_fail if n_fail else float("nan")
    tnr = tn / n_pass if n_pass else float("nan")
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tpr if n_fail else 0.0

    print(f"n_labeled={len(labeled)}")
    print(f"n_FAIL={n_fail} n_PASS={n_pass}")
    print(f"confusion FAIL-positive: tp={tp} fp={fp} tn={tn} fn={fn}")
    print(f"TPR={tpr:.3f}  (judge catches human FAILs)")
    if n_pass:
        print(f"TNR={tnr:.3f}  (judge passes human PASSes)")
    else:
        print("TNR=n/a  (no human PASS labels)")
    print(f"precision_FAIL={prec:.3f} recall_FAIL={rec:.3f}")
    print(f"disagreements={len(disagreements)}")
    for r in disagreements[:15]:
        print(
            f"  {r['run_id']} {r['unit_id']}: human={r['human_verdict']} "
            f"judge={r['judge_verdict']} | {r.get('text','')[:80]}"
        )
    gate = "PASS" if (n_fail and tpr >= 0.8 and (not n_pass or tnr >= 0.8)) else "FAIL"
    if not n_fail:
        gate = "FAIL"
    print(f"alignment_gate={gate} (need TPR>=0.8 and TNR>=0.8 when PASS labels exist)")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("export")
    e.add_argument("--run-id", action="append", required=True)
    e.add_argument("--judge", required=True, choices=["groundedness", "specificity", "actionability"])
    e.add_argument("--out", type=Path, required=True)
    e.add_argument("--claim-limit", type=int, default=20)

    s = sub.add_parser("score")
    s.add_argument("--csv", type=Path, required=True)

    args = p.parse_args()
    if args.cmd == "export":
        asyncio.run(_export(args))
    else:
        _score(args)


if __name__ == "__main__":
    main()
