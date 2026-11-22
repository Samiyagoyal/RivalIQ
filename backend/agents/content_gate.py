"""
Content quality gate — refuse confident artifacts on thin/unusable scrapes.
Also caps theme/insight volume on thin inputs (Level-1 taxonomy).
Thresholds live in config (aligned with evals/tests/checks.py Level-1).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from config import (
    MIN_CHUNK_CHARS,
    MIN_PRINTABLE_RATIO,
    SEVERELY_THIN_CHARS,
    SEVERELY_THIN_MAX_THEMES,
    SEVERELY_THIN_MAX_INSIGHTS,
    MODERATELY_THIN_CHARS,
    MODERATELY_THIN_MAX_THEMES,
    MODERATELY_THIN_MAX_INSIGHTS,
)

logger = logging.getLogger(__name__)


def printable_ratio(text: str) -> float:
    if not text:
        return 0.0
    ok = sum(1 for c in text if c.isprintable() or c.isspace())
    return ok / len(text)


def filter_usable_chunks(
    chunks: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """
    Keep chunks that meet min chars + printable ratio.
    Returns (usable_chunks, drop_reasons).
    """
    usable: List[Dict[str, Any]] = []
    drops: List[str] = []
    for c in chunks:
        text = (c.get("text") or "").strip()
        cid = c.get("chunk_id") or "?"
        if len(text) < MIN_CHUNK_CHARS:
            reason = f"drop {cid}: too short ({len(text)} < {MIN_CHUNK_CHARS})"
            drops.append(reason)
            logger.info(reason)
            continue
        ratio = printable_ratio(text)
        if ratio < MIN_PRINTABLE_RATIO:
            reason = (
                f"drop {cid}: low printable ratio "
                f"({ratio:.2f} < {MIN_PRINTABLE_RATIO})"
            )
            drops.append(reason)
            logger.info(reason)
            continue
        usable.append(c)
    return usable, drops


def assess_content(chunks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Summarize content quality for a run.
    flagged=True when there is no meaningful content to analyze confidently.
    """
    usable, drops = filter_usable_chunks(chunks)
    total_chars = sum(len((c.get("text") or "")) for c in usable)
    flagged = (not usable) or (total_chars < SEVERELY_THIN_CHARS)
    reason = None
    if not usable:
        reason = "no usable chunks after min-length/printable gate"
    elif total_chars < SEVERELY_THIN_CHARS:
        reason = (
            f"severely thin content ({total_chars} < {SEVERELY_THIN_CHARS} chars)"
        )
    return {
        "flagged": flagged,
        "reason": reason,
        "usable_chunks": usable,
        "dropped": drops,
        "total_usable_chars": total_chars,
        "n_input_chunks": len(chunks),
        "n_usable_chunks": len(usable),
    }


def thin_input_limits(total_chars: int) -> Optional[Tuple[int, int]]:
    """
    Return (max_themes, max_insights) for thin inputs, or None if no cap.
    Aligned with evals/tests/checks.check_thin_input_theme_insight_caps.
    """
    if total_chars < SEVERELY_THIN_CHARS:
        return SEVERELY_THIN_MAX_THEMES, SEVERELY_THIN_MAX_INSIGHTS
    if total_chars < MODERATELY_THIN_CHARS:
        return MODERATELY_THIN_MAX_THEMES, MODERATELY_THIN_MAX_INSIGHTS
    return None


def apply_thin_input_caps(
    insights: List[Dict[str, Any]],
    themes: List[Dict[str, Any]],
    total_chars: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """
    Cap insight/theme counts on thin sources.
    Keeps highest-confidence insights and highest-severity themes.
    Re-maps theme insight_indices to the kept insight list.
    """
    limits = thin_input_limits(total_chars)
    stats: Dict[str, Any] = {
        "total_chars": total_chars,
        "capped": False,
        "max_themes": None,
        "max_insights": None,
        "insights_before": len(insights),
        "themes_before": len(themes),
    }
    if not limits:
        return insights, themes, stats

    max_themes, max_insights = limits
    stats["max_themes"] = max_themes
    stats["max_insights"] = max_insights

    # Rank insights by confidence (desc), stable on original index
    ranked_ins = sorted(
        enumerate(insights),
        key=lambda pair: (
            float(pair[1].get("confidence") or 0.0),
            abs(float(pair[1].get("sentiment_score") or 0.0)),
        ),
        reverse=True,
    )
    keep_ins_idx = sorted(i for i, _ in ranked_ins[:max_insights])
    old_to_new = {old: new for new, old in enumerate(keep_ins_idx)}
    capped_insights = [insights[i] for i in keep_ins_idx]

    # Rank themes by severity; remap insight_indices
    ranked_th = sorted(
        themes,
        key=lambda t: float(t.get("severity_score") or 0.0),
        reverse=True,
    )
    capped_themes: List[Dict[str, Any]] = []
    for th in ranked_th[:max_themes]:
        th = dict(th)
        new_indices = []
        for idx in th.get("insight_indices") or []:
            if isinstance(idx, int) and idx in old_to_new:
                new_indices.append(old_to_new[idx])
        th["insight_indices"] = new_indices
        th["frequency"] = len(new_indices) or th.get("frequency") or 1
        capped_themes.append(th)

    # Ensure every kept insight is claimed by at least one theme when possible
    claimed = set()
    for th in capped_themes:
        claimed.update(th.get("insight_indices") or [])
    unclaimed = [i for i in range(len(capped_insights)) if i not in claimed]
    if unclaimed and capped_themes:
        # Attach leftovers to the top theme
        top = capped_themes[0]
        top["insight_indices"] = list(top.get("insight_indices") or []) + unclaimed
        top["frequency"] = len(top["insight_indices"])

    stats["capped"] = (
        len(capped_insights) < len(insights) or len(capped_themes) < len(themes)
    )
    stats["insights_after"] = len(capped_insights)
    stats["themes_after"] = len(capped_themes)
    if stats["capped"]:
        logger.info(
            f"thin_input_caps chars={total_chars}: "
            f"insights {len(insights)}→{len(capped_insights)} "
            f"themes {len(themes)}→{len(capped_themes)} "
            f"(max {max_insights}/{max_themes})"
        )
    return capped_insights, capped_themes, stats
