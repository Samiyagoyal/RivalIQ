"""
Level-1 quality gates from Phase 1 taxonomy (code-catchable rows).

Known-bad fixtures are xfail until product gates land — CI stays green while
encoding the contract. Known-good fixtures must pass.

Run:
  PYTHONPATH=. pytest evals/tests/test_level1_taxonomy_gates.py -q
"""
from __future__ import annotations

import pytest

from checks import (
    check_overbroad_chunk_attribution,
    check_quote_in_cited_chunks,
    check_thin_content_no_confident_artifact,
    check_thin_input_theme_insight_caps,
    total_chunk_chars,
)

# Cleared after groundedness + thin-input caps product gates (2026-11).
XFAIL_THIN_ARTIFACT: set[str] = set()
XFAIL_OVERBROAD: set[str] = set()
XFAIL_THIN_CAPS: set[str] = set()
XFAIL_QUOTE_IN_CHUNK: set[str] = set()
# Capture quirk: Writer citations got ins_live_* IDs not restored from insights.json
XFAIL_CITATION_IDS = {"run_01", "run_08", "run_15"}


def _xfail_if_known(run_id: str, expected: set[str], violations: list[str], reason: str) -> None:
    """Only xfail when the fixture still violates; do not mask newly-fixed runs."""
    if violations and run_id in expected:
        pytest.xfail(reason)


def test_thin_content_no_confident_artifact(data):
    """Taxonomy: empty/useless chunks must not yield a long artifact."""
    rid = data["run_id"]
    violations = check_thin_content_no_confident_artifact(data)
    _xfail_if_known(
        rid,
        XFAIL_THIN_ARTIFACT,
        violations,
        "known thin scrape still produced artifact (taxonomy)",
    )
    assert not violations, f"{rid}: " + "; ".join(violations)


def test_overbroad_chunk_attribution(data):
    """Taxonomy: insights should not cite every chunk by default."""
    rid = data["run_id"]
    violations = check_overbroad_chunk_attribution(data)
    _xfail_if_known(
        rid,
        XFAIL_OVERBROAD,
        violations,
        "known over-broad chunk_ids on insights (taxonomy)",
    )
    assert not violations, f"{rid}: " + "; ".join(violations)


def test_thin_input_theme_insight_caps(data):
    """Taxonomy: unnecessary themes from very little information."""
    rid = data["run_id"]
    violations = check_thin_input_theme_insight_caps(data)
    _xfail_if_known(
        rid,
        XFAIL_THIN_CAPS,
        violations,
        "known theme/insight over-extraction on thin input (taxonomy)",
    )
    assert not violations, f"{rid}: " + "; ".join(violations)


def test_quote_in_cited_chunks(data):
    """Taxonomy (partial): quote should appear in cited chunk text."""
    rid = data["run_id"]
    violations = check_quote_in_cited_chunks(data)
    _xfail_if_known(
        rid,
        XFAIL_QUOTE_IN_CHUNK,
        violations,
        "known quote not locatable in cited chunks (taxonomy / paraphrase)",
    )
    assert not violations, f"{rid}: " + "; ".join(violations)


def test_taxonomy_gate_summary(all_runs):
    """Non-failing summary: how many fixtures currently violate each gate."""
    rows = []
    for data in all_runs:
        rows.append({
            "run_id": data["run_id"],
            "chars": total_chunk_chars(data),
            "thin_artifact": check_thin_content_no_confident_artifact(data),
            "overbroad": check_overbroad_chunk_attribution(data),
            "thin_caps": check_thin_input_theme_insight_caps(data),
            "quote": check_quote_in_cited_chunks(data),
        })

    def rate(key: str) -> tuple[int, int]:
        bad = sum(1 for r in rows if r[key])
        return bad, len(rows)

    summary = {
        "thin_artifact": rate("thin_artifact"),
        "overbroad": rate("overbroad"),
        "thin_caps": rate("thin_caps"),
        "quote": rate("quote"),
    }
    # Always pass — this is observability for Phase 6 tracking
    assert summary["thin_artifact"][1] >= 1
    print("\n[Level-1 taxonomy gate rates] violations/total:")
    for k, (bad, total) in summary.items():
        print(f"  {k}: {bad}/{total}")
