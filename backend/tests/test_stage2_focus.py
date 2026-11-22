"""Stage 2 scoped-focus helpers (no network)."""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from agents.focus_scope import (
    tokenize_focus,
    rank_chunks_by_focus,
    format_focus_context,
    prioritize_insights_by_focus,
    prioritize_themes_by_focus,
)


def test_tokenize_focus():
    toks = tokenize_focus("incident management", ["Service Cloud"])
    assert "incident" in toks
    assert "management" in toks
    assert "service" in toks
    assert "cloud" in toks


def test_rank_prefers_focus_hits():
    chunks = [
        {"text": "Homepage nav About Careers Contact", "chunk_id": "a"},
        {"text": "Guide to incident management and on-call rotations", "chunk_id": "b"},
        {"text": "Pricing FAQ shipping returns", "chunk_id": "c"},
        {"text": "More on incident response SLAs", "chunk_id": "d"},
        {"text": "Cookie policy privacy", "chunk_id": "e"},
    ]
    out, stats = rank_chunks_by_focus(chunks, "incident management")
    assert stats["applied"] is True
    assert out[0]["chunk_id"] in ("b", "d")
    assert stats["n_with_hit"] >= 2
    assert stats["n_out"] >= max(1, int(0.4 * len(chunks)))


def test_rank_keeps_all_when_no_hits():
    chunks = [
        {"text": "alpha beta", "chunk_id": "1"},
        {"text": "gamma delta", "chunk_id": "2"},
    ]
    out, stats = rank_chunks_by_focus(chunks, "incident management")
    assert stats["applied"] is True
    assert len(out) == 2
    assert stats["hit_rate"] == 0.0


def test_rank_noop_without_focus():
    chunks = [{"text": "anything", "chunk_id": "1"}]
    out, stats = rank_chunks_by_focus(chunks, None)
    assert stats["applied"] is False
    assert out == chunks


def test_format_focus_context():
    text = format_focus_context(
        company="Salesforce",
        focus_area="incident management",
        our_angle="ITSM competitor",
        key_questions=["How do they price?"],
        sector="Enterprise SaaS",
        description="CRM and service cloud vendor",
    )
    assert "SCOPED ANALYSIS CONTEXT" in text
    assert "BINDING" in text
    assert "Salesforce" in text
    assert "incident management" in text
    assert "ITSM competitor" in text
    assert "How do they price?" in text
    assert "Enterprise SaaS" in text
    assert "CRM and service cloud" in text
    assert format_focus_context(company="X") == ""


def test_prioritize_insights_prefers_focus():
    insights = [
        {"text": "Nice homepage redesign", "quote": "looks pretty", "confidence": 0.8},
        {"text": "Incident management SLAs are weak", "quote": "incident management fails", "confidence": 0.7},
        {"text": "Office snacks are good", "quote": "free snacks", "confidence": 0.9},
        {"text": "On-call incident response is slow", "quote": "incident response lag", "confidence": 0.6},
    ]
    out, stats = prioritize_insights_by_focus(
        insights, focus_area="incident management"
    )
    assert stats["applied"] is True
    assert stats["n_with_hit"] >= 2
    assert stats["n_out"] == stats["n_in"]  # soft-rank: keep all insights
    assert "incident" in (out[0].get("text") or "").lower()
    assert all("focus_match_score" in i for i in out)


def test_prioritize_themes_boosts_severity():
    themes = [
        {"name": "Office culture", "description": "snacks and perks", "severity_score": 0.9},
        {"name": "Incident SLAs", "description": "poor incident management", "severity_score": 0.5},
    ]
    out, stats = prioritize_themes_by_focus(themes, focus_area="incident management")
    assert stats["applied"] is True
    assert out[0]["name"] == "Incident SLAs"
    assert out[0]["severity_score"] > 0.5
    assert out[0]["focus_match_score"] > 0
