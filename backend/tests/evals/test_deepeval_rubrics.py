"""
DeepEval G-Eval rubrics aligned with RivalIQ EVAL_THRESHOLDS.

Default: skipped unless RUN_LLM_EVALS=1 and ANTHROPIC_API_KEY (or OPENAI_API_KEY) is set.
Deterministic fixture tests in test_fixture_schema.py always run ($0).

Run LLM evals (uses credits):
  cd backend && RUN_LLM_EVALS=1 uv run pytest tests/evals/test_deepeval_rubrics.py -q
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from config import EVAL_THRESHOLDS, ANTHROPIC_API_KEY
from fixtures.loader import load_fixture_run

RUN_LLM = os.getenv("RUN_LLM_EVALS", "").lower() in ("1", "true", "yes")
HAS_KEY = bool(ANTHROPIC_API_KEY or os.getenv("OPENAI_API_KEY"))
SKIP_LLM = pytest.mark.skipif(
    not (RUN_LLM and HAS_KEY),
    reason="Set RUN_LLM_EVALS=1 and ANTHROPIC_API_KEY to run DeepEval G-Eval (uses credits)",
)


def _build_metrics():
    from deepeval.metrics import GEval
    from deepeval.test_case import LLMTestCaseParams

    common = dict(
        evaluation_params=[
            LLMTestCaseParams.INPUT,
            LLMTestCaseParams.ACTUAL_OUTPUT,
            LLMTestCaseParams.RETRIEVAL_CONTEXT,
        ],
        threshold=0.5,
    )
    return [
        GEval(
            name="Relevance",
            criteria="Does the artifact correctly address the competitive theme described in the input?",
            evaluation_steps=[
                "Identify the theme from the input",
                "Check that the artifact responds to that theme",
                "Penalize off-topic or generic filler",
            ],
            threshold=EVAL_THRESHOLDS["relevance"],
            **{k: v for k, v in common.items() if k != "threshold"},
        ),
        GEval(
            name="EvidenceCoverage",
            criteria="Are major claims supported by the retrieval context / citations?",
            evaluation_steps=[
                "List key claims in the artifact",
                "Check each claim against retrieval context",
                "Penalize unsupported claims",
            ],
            threshold=EVAL_THRESHOLDS["evidence_coverage"],
            **{k: v for k, v in common.items() if k != "threshold"},
        ),
        GEval(
            name="Actionability",
            criteria="Does the artifact provide concrete, usable next steps (talk tracks, questions, moves)?",
            evaluation_steps=[
                "Look for talk tracks, discovery questions, or concrete recommendations",
                "Score higher when a seller/PMM could use it immediately",
            ],
            threshold=EVAL_THRESHOLDS["actionability"],
            **{k: v for k, v in common.items() if k != "threshold"},
        ),
    ]


@SKIP_LLM
def test_battlecard_geval_against_fixture():
    pytest.importorskip("deepeval")
    from deepeval import assert_test
    from deepeval.test_case import LLMTestCase

    data = load_fixture_run("acme_saas_v1")
    art = data["artifact"]
    theme = next(
        (t for t in data["themes"] if t.get("name") == art.get("theme_name")),
        data["themes"][0],
    )
    context = [
        f"{ins.get('text')} | quote: {ins.get('quote')}"
        for ins in data["insights"]
    ]
    for c in art.get("citations") or []:
        context.append(f"citation: {c.get('source')} — {c.get('quote')}")

    test_case = LLMTestCase(
        input=f"Theme: {theme.get('name')} — {theme.get('description')}",
        actual_output=art["content"],
        retrieval_context=context,
    )
    metrics = _build_metrics()
    assert_test(test_case, metrics)


def test_rubric_names_documented():
    """Sanity: our five runtime rubrics stay documented even when LLM evals are skipped."""
    assert set(EVAL_THRESHOLDS.keys()) == {
        "relevance",
        "evidence_coverage",
        "hallucination_risk",
        "actionability",
        "freshness",
    }
