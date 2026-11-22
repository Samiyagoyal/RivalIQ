"""
Stage 2 — scoped competitive focus helpers.

Soft ranking by keyword overlap + prompt preamble for extract/cluster/writer.
When focus is set, insights and themes are prioritized by context match.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


def tokenize_focus(focus_area: str, extra: Optional[List[str]] = None) -> List[str]:
    """Split focus into lowercase tokens (len>2), plus optional extras."""
    parts = re.split(r"[\s,/|;+\-]+", (focus_area or "").lower())
    tokens = [p for p in parts if len(p) > 2]
    for e in extra or []:
        for p in re.split(r"[\s,/|;+\-]+", (e or "").lower()):
            if len(p) > 2 and p not in tokens:
                tokens.append(p)
    return tokens


def focus_tokens_from_context(
    *,
    focus_area: Optional[str] = None,
    our_angle: Optional[str] = None,
    key_questions: Optional[List[str]] = None,
    sector: Optional[str] = None,
    description: Optional[str] = None,
) -> List[str]:
    """Build ranking tokens from all context fields."""
    extras = [our_angle or "", sector or "", description or ""] + list(key_questions or [])
    return tokenize_focus(focus_area or "", extras)


def chunk_focus_score(text: str, tokens: List[str]) -> int:
    if not tokens or not text:
        return 0
    lower = text.lower()
    return sum(1 for t in tokens if t in lower)


def rank_chunks_by_focus(
    chunks: List[Dict[str, Any]],
    focus_area: Optional[str],
    *,
    keep_min_fraction: float = 0.4,
    our_angle: Optional[str] = None,
    key_questions: Optional[List[str]] = None,
    sector: Optional[str] = None,
    description: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Soft-rank chunks by focus keyword hits. Keeps all chunks if focus empty.
    Never drops below keep_min_fraction of input (or at least 1 chunk).
    """
    stats: Dict[str, Any] = {
        "focus_area": focus_area or "",
        "applied": False,
        "n_in": len(chunks),
        "n_out": len(chunks),
        "tokens": [],
        "hit_rate": 0.0,
    }
    has_context = bool(focus_area or our_angle or key_questions or sector or description)
    if not has_context or not chunks:
        return chunks, stats

    tokens = focus_tokens_from_context(
        focus_area=focus_area,
        our_angle=our_angle,
        key_questions=key_questions,
        sector=sector,
        description=description,
    )
    stats["tokens"] = tokens
    if not tokens:
        return chunks, stats

    scored = []
    hits = 0
    for c in chunks:
        score = chunk_focus_score(c.get("text") or "", tokens)
        if score > 0:
            hits += 1
        scored.append((score, c))
    scored.sort(key=lambda x: (-x[0], -(len(x[1].get("text") or ""))))

    keep_n = max(1, int(len(chunks) * keep_min_fraction + 0.999))
    with_hit = [c for s, c in scored if s > 0]
    without = [c for s, c in scored if s == 0]
    ranked = with_hit + without
    if with_hit:
        out = ranked[: max(keep_n, len(with_hit))]
    else:
        out = ranked

    stats["applied"] = True
    stats["n_out"] = len(out)
    stats["n_with_hit"] = len(with_hit)
    stats["hit_rate"] = round(hits / len(chunks), 3) if chunks else 0.0
    return out, stats


def insight_focus_score(insight: Dict[str, Any], tokens: List[str]) -> int:
    """Score an insight against focus tokens (text + quote + persona)."""
    if not tokens:
        return 0
    blob = " ".join(
        [
            str(insight.get("text") or ""),
            str(insight.get("quote") or ""),
            str(insight.get("persona") or ""),
        ]
    )
    return chunk_focus_score(blob, tokens)


def prioritize_insights_by_focus(
    insights: List[Dict[str, Any]],
    *,
    focus_area: Optional[str] = None,
    our_angle: Optional[str] = None,
    key_questions: Optional[List[str]] = None,
    sector: Optional[str] = None,
    description: Optional[str] = None,
    keep_min_fraction: float = 0.5,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Attach focus_match_score and sort high→low. Keeps ALL insights (no hard drop)
    so off-focus signals remain available; on-focus ones simply rank first.
    keep_min_fraction is unused (retained for call-site compat).
    """
    _ = keep_min_fraction  # soft-rank only; do not truncate
    stats: Dict[str, Any] = {
        "applied": False,
        "n_in": len(insights),
        "n_out": len(insights),
        "n_with_hit": 0,
    }
    tokens = focus_tokens_from_context(
        focus_area=focus_area,
        our_angle=our_angle,
        key_questions=key_questions,
        sector=sector,
        description=description,
    )
    if not tokens or not insights:
        return insights, stats

    scored = []
    hits = 0
    for ins in insights:
        score = insight_focus_score(ins, tokens)
        # Blend LLM focus_relevance (0–1) into ranking when present
        try:
            fr = float(ins.get("focus_relevance"))
            score = score + int(round(fr * 3))
        except (TypeError, ValueError):
            pass
        if score > 0:
            hits += 1
        enriched = dict(ins)
        enriched["focus_match_score"] = score
        # Soft confidence bump for on-focus insights (cap 1.0)
        if score > 0:
            try:
                conf = float(enriched.get("confidence") or 0.5)
                enriched["confidence"] = round(min(1.0, conf + 0.05 * min(score, 3)), 3)
            except (TypeError, ValueError):
                pass
        scored.append((score, enriched))

    # Sort by focus match, then LLM focus_relevance, then confidence — keep everyone
    scored.sort(
        key=lambda x: (
            -x[0],
            -float(x[1].get("focus_relevance") or 0),
            -float(x[1].get("confidence") or 0),
        )
    )
    out = [c for _, c in scored]

    stats["applied"] = True
    stats["n_out"] = len(out)
    stats["n_with_hit"] = hits
    stats["tokens"] = tokens
    return out, stats


def prioritize_themes_by_focus(
    themes: List[Dict[str, Any]],
    *,
    focus_area: Optional[str] = None,
    our_angle: Optional[str] = None,
    key_questions: Optional[List[str]] = None,
    sector: Optional[str] = None,
    description: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Score themes by context match; boost severity for on-focus themes; sort by
    focus_match then severity.
    """
    stats: Dict[str, Any] = {"applied": False, "n_in": len(themes), "n_out": len(themes)}
    tokens = focus_tokens_from_context(
        focus_area=focus_area,
        our_angle=our_angle,
        key_questions=key_questions,
        sector=sector,
        description=description,
    )
    if not tokens or not themes:
        return themes, stats

    enriched = []
    for t in themes:
        blob = " ".join(
            [
                str(t.get("name") or ""),
                str(t.get("description") or ""),
                str(t.get("differentiation_move") or ""),
            ]
        )
        score = chunk_focus_score(blob, tokens)
        row = dict(t)
        row["focus_match_score"] = score
        try:
            sev = float(row.get("severity_score") or 0.0)
        except (TypeError, ValueError):
            sev = 0.0
        if score > 0:
            # Boost severity for on-focus themes (cap 1.0)
            row["severity_score"] = round(min(1.0, sev + 0.08 * min(score, 4)), 3)
            row["is_weakness"] = row.get("is_weakness", True) if sev >= 0.3 or score >= 2 else row.get("is_weakness")
        enriched.append((score, float(row.get("severity_score") or 0), row))

    enriched.sort(key=lambda x: (-x[0], -x[1]))
    out = [r for _, __, r in enriched]
    stats["applied"] = True
    stats["n_out"] = len(out)
    stats["n_with_hit"] = sum(1 for s, _, __ in enriched if s > 0)
    return out, stats


def format_focus_context(
    *,
    company: str,
    focus_area: Optional[str] = None,
    our_angle: Optional[str] = None,
    key_questions: Optional[List[str]] = None,
    sector: Optional[str] = None,
    description: Optional[str] = None,
) -> str:
    """
    Strong prompt preamble for extract / cluster / writer.
    Empty only when no context fields are set.
    """
    if not (focus_area or our_angle or key_questions or sector or description):
        return ""
    lines = [
        "═══ SCOPED ANALYSIS CONTEXT (BINDING) ═══",
        f"- Company: {company}",
        "You MUST prioritize signals that match this context.",
        "Down-rank or omit insights/themes that are unrelated to the focus,",
        "even if they appear frequently in the source text.",
    ]
    if sector:
        lines.append(f"- Sector / industry: {sector}")
    if description:
        lines.append(f"- Company context: {description}")
    if focus_area:
        lines.append(f"- Focus area (PRIMARY): {focus_area}")
    if our_angle:
        lines.append(f"- Our product / angle: {our_angle}")
    if key_questions:
        lines.append("- Key questions to answer:")
        for q in key_questions:
            q = (q or "").strip()
            if q:
                lines.append(f"  - {q}")
    lines.append("═══════════════════════════════════════")
    lines.append("")
    return "\n".join(lines)


def focus_dict_from_competitor(comp: Any) -> Dict[str, Any]:
    """Read focus fields from a Competitor ORM row (may be missing on old DBs)."""
    questions_raw = getattr(comp, "key_questions", None) or ""
    questions: List[str] = []
    if questions_raw:
        try:
            import json
            parsed = json.loads(questions_raw)
            if isinstance(parsed, list):
                questions = [str(x) for x in parsed]
            else:
                questions = [q.strip() for q in str(questions_raw).split("\n") if q.strip()]
        except Exception:
            questions = [q.strip() for q in str(questions_raw).split("\n") if q.strip()]
    return {
        "focus_area": getattr(comp, "focus_area", None) or None,
        "our_angle": getattr(comp, "our_angle", None) or None,
        "key_questions": questions,
        "sector": getattr(comp, "sector", None) or None,
        "description": getattr(comp, "description", None) or None,
    }
