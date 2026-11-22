"""
Phase 3 binary judges — optional live tests (uses LLM credits).

  RUN_LLM_JUDGES=1 PYTHONPATH=backend:evals/tests pytest evals/tests/test_phase3_judges.py -q
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[1]
REPO = EVALS.parent
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(EVALS))

RUN = os.getenv("RUN_LLM_JUDGES", "").lower() in ("1", "true", "yes")

pytestmark = pytest.mark.skipif(
    not RUN,
    reason="Set RUN_LLM_JUDGES=1 to run Phase 3 judges (uses credits)",
)


def test_judge_prompt_files_exist():
    for name in ("groundedness", "specificity", "actionability"):
        p = EVALS / "judges" / f"{name}.md"
        assert p.exists() and p.stat().st_size > 50


@pytest.mark.asyncio
async def test_groundedness_smoke_run_03():
    from judges.runner import run_groundedness
    from checks import load_run

    data = load_run(EVALS / "fixtures" / "run_03")
    out = await run_groundedness(data, limit=3)
    s = out["summary"]
    assert s["n_claims"] >= 1
    assert 0.0 <= s["pass_rate"] <= 1.0


@pytest.mark.asyncio
async def test_specificity_and_actionability_smoke_run_03():
    from judges.runner import run_specificity, run_actionability
    from checks import load_run

    data = load_run(EVALS / "fixtures" / "run_03")
    spec = await run_specificity(data)
    act = await run_actionability(data)
    assert spec["summary"]["n"] >= 1
    assert act["summary"]["verdict"] in ("PASS", "FAIL")
    assert act["summary"]["n"] >= 1
    assert len(act["results"]) == act["summary"]["n"]
