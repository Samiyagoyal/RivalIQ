#!/usr/bin/env python3
"""
Phase 3 — run binary LLM judges over eval fixtures.

Examples:
  cd backend && PYTHONPATH=. python ../evals/scripts/run_judges.py --run-id run_03
  PYTHONPATH=backend:evals/tests python evals/scripts/run_judges.py \\
      --run-id run_03 --run-id run_13 --judges groundedness,specificity,actionability

Results append to evals/results/results.jsonl; raw verdicts cached under
evals/results/judge_cache/.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

EVALS = Path(__file__).resolve().parents[1]
REPO = EVALS.parent
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(EVALS / "tests"))
sys.path.insert(0, str(EVALS))

from judges.runner import run_all_for_fixture  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser(description="Run Phase 3 binary LLM judges")
    p.add_argument("--run-id", action="append", default=[], help="Fixture run id (repeatable)")
    p.add_argument("--all", action="store_true", help="All fixtures with meta.json")
    p.add_argument(
        "--judges",
        default="groundedness,specificity,actionability",
        help="Comma list: groundedness,specificity,actionability",
    )
    p.add_argument("--claim-limit", type=int, default=None, help="Max groundedness claims per run")
    p.add_argument("--out", type=Path, default=None, help="Write JSON summary path")
    args = p.parse_args()

    fixtures = EVALS / "fixtures"
    if args.all:
        run_dirs = sorted(
            d for d in fixtures.iterdir()
            if d.is_dir() and (d / "meta.json").exists()
        )
    else:
        if not args.run_id:
            raise SystemExit("Provide --run-id or --all")
        run_dirs = []
        for rid in args.run_id:
            d = fixtures / rid
            if not (d / "meta.json").exists():
                raise SystemExit(f"Missing fixture: {d}")
            run_dirs.append(d)

    judges = [j.strip() for j in args.judges.split(",") if j.strip()]
    summaries = []

    async def _run():
        for d in run_dirs:
            print(f"\n=== {d.name} judges={judges} ===")
            out = await run_all_for_fixture(d, judges, claim_limit=args.claim_limit)
            summaries.append(out)
            if "groundedness" in out:
                s = out["groundedness"]["summary"]
                print(f"  groundedness: {s['n_pass']}/{s['n_claims']} pass_rate={s['pass_rate']}")
                for f in s["failing"][:5]:
                    print(f"    FAIL {f['pair_id']}: {f['critique']}")
            if "specificity" in out:
                s = out["specificity"]["summary"]
                print(f"  specificity: {s['n_pass']}/{s['n']} pass_rate={s['pass_rate']}")
                for f in s["failing"][:5]:
                    print(f"    FAIL {f['theme']}: {f['critique']}")
            if "actionability" in out:
                s = out["actionability"]["summary"]
                if "n" in s:
                    print(
                        f"  actionability: {s['n_pass']}/{s['n']} pass_rate={s['pass_rate']} "
                        f"(artifact={s.get('verdict')})"
                    )
                else:
                    print(f"  actionability: {s['verdict']} — {s['critique']}")

    asyncio.run(_run())

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(summaries, indent=2, ensure_ascii=False) + "\n")
        print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
