"""
Stage 2 — scoped competitive focus helpers.

Soft chunk ranking by keyword overlap (weak proxy; human spot-check still required).
Formats focus context for writer prompts without changing artifact schema.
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
    if not focus_area or not chunks:
        return chunks, stats

    extras = [our_angle or ""] + list(key_questions or [])
    tokens = tokenize_focus(focus_area, extras)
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
    # Prefer chunks with score>0; pad with top unscored to keep_n
    with_hit = [c for s, c in scored if s > 0]
    without = [c for s, c in scored if s == 0]
    ranked = with_hit + without
    # Soft: if any hits, put hits first but still keep enough volume
    if with_hit:
        out = ranked[: max(keep_n, len(with_hit))]
    else:
        out = ranked  # no keyword hits — keep all (don't over-filter)

    stats["applied"] = True
    stats["n_out"] = len(out)
    stats["n_with_hit"] = len(with_hit)
    stats["hit_rate"] = round(hits / len(chunks), 3) if chunks else 0.0
    return out, stats


def format_focus_context(
    *,
    company: str,
    focus_area: Optional[str] = None,
    our_angle: Optional[str] = None,
    key_questions: Optional[List[str]] = None,
) -> str:
    """Prompt preamble for writer/cluster context. Empty if no focus."""
    if not (focus_area or our_angle or key_questions):
        return ""
    lines = [
        "SCOPED ANALYSIS CONTEXT (stay on this focus; ignore unrelated competitor noise):",
        f"- Company: {company}",
    ]
    if focus_area:
        lines.append(f"- Focus area: {focus_area}")
    if our_angle:
        lines.append(f"- Our product / angle: {our_angle}")
    if key_questions:
        lines.append("- Key questions:")
        for q in key_questions:
            q = (q or "").strip()
            if q:
                lines.append(f"  - {q}")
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
    }
