"""
Deterministic ($0) schema / quality asserts against golden fixtures.
Run: cd backend && uv run pytest tests/evals/test_fixture_schema.py -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

# Ensure backend root is on path when pytest is invoked from repo root
BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from config import EVAL_THRESHOLDS
from fixtures.loader import load_fixture_run, list_fixture_runs


REQUIRED_INSIGHT_KEYS = {
    "text", "sentiment", "sentiment_score", "persona", "quote", "confidence"
}
REQUIRED_THEME_KEYS = {
    "name", "description", "severity_score", "is_weakness", "insight_indices"
}
REQUIRED_EVAL_KEYS = {
    "relevance", "evidence_coverage", "hallucination_risk",
    "actionability", "freshness", "overall_score", "flagged",
}


@pytest.fixture(scope="module")
def fixture_data():
    runs = list_fixture_runs()
    assert runs, "No fixture runs found under backend/fixtures/runs/"
    return load_fixture_run(runs[0]["id"])


def test_fixture_list_nonempty():
    assert len(list_fixture_runs()) >= 1


def test_manifest_has_competitor(fixture_data):
    manifest = fixture_data["manifest"]
    assert manifest.get("id")
    comp = manifest.get("competitor") or {}
    assert comp.get("name")


def test_sources_nonempty_with_content(fixture_data):
    sources = fixture_data["sources"]
    assert len(sources) >= 1
    for s in sources:
        assert s.get("source_type")
        assert s.get("raw_content") and len(s["raw_content"]) > 50


def test_insights_schema(fixture_data):
    insights = fixture_data["insights"]
    assert len(insights) >= 3
    for ins in insights:
        missing = REQUIRED_INSIGHT_KEYS - set(ins.keys())
        assert not missing, f"Insight missing keys: {missing}"
        assert isinstance(ins["text"], str) and len(ins["text"]) > 10
        assert -1.0 <= float(ins["sentiment_score"]) <= 1.0
        assert 0.0 <= float(ins["confidence"]) <= 1.0


def test_themes_schema_and_links(fixture_data):
    themes = fixture_data["themes"]
    insights = fixture_data["insights"]
    assert len(themes) >= 2
    weakness_count = 0
    for t in themes:
        missing = REQUIRED_THEME_KEYS - set(t.keys())
        assert not missing, f"Theme missing keys: {missing}"
        assert 0.0 <= float(t["severity_score"]) <= 1.0
        for idx in t["insight_indices"]:
            assert 0 <= idx < len(insights)
        if t.get("is_weakness"):
            weakness_count += 1
    assert weakness_count >= 1


def test_artifact_has_citations_and_eval(fixture_data):
    art = fixture_data["artifact"]
    assert art.get("content") and len(art["content"]) > 100
    citations = art.get("citations") or []
    assert isinstance(citations, list) and len(citations) >= 1
    for c in citations:
        assert c.get("quote") or c.get("source")
    ev = art.get("evaluation") or {}
    missing = REQUIRED_EVAL_KEYS - set(ev.keys())
    assert not missing, f"Evaluation missing keys: {missing}"


def test_evaluation_meets_thresholds(fixture_data):
    """Golden battlecard should clear production EVAL_THRESHOLDS."""
    ev = fixture_data["artifact"]["evaluation"]
    for metric, threshold in EVAL_THRESHOLDS.items():
        assert float(ev[metric]) >= threshold, (
            f"{metric}={ev[metric]} below threshold {threshold}"
        )
    assert ev["flagged"] is False
    assert float(ev["overall_score"]) >= 0.6


def test_report_swot_shape(fixture_data):
    report = fixture_data["report"]
    swot = report.get("swot") or {}
    for key in ("strengths", "weaknesses", "opportunities", "threats"):
        assert isinstance(swot.get(key), list)
        assert len(swot[key]) >= 1
    assert report.get("positioning_angle")
    assert isinstance(report.get("top_weaknesses"), list)
    assert len(report["top_weaknesses"]) >= 1


def test_artifact_content_mentions_evidence(fixture_data):
    """Cheap groundedness proxy: artifact text should echo a known quote fragment."""
    art = fixture_data["artifact"]["content"].lower()
    quotes = [
        (c.get("quote") or "")[:40].lower()
        for c in fixture_data["artifact"].get("citations", [])
        if c.get("quote")
    ]
    assert quotes, "Need at least one citation quote"
    assert any(q and q in art for q in quotes), (
        "Artifact should include at least one citation quote fragment"
    )
