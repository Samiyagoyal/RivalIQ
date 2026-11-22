"""
Content quality gate — refuse confident artifacts on thin/unusable scrapes.
Also caps theme/insight volume on thin inputs (Level-1 taxonomy).
Stage 1: shallow heuristics for hub/PDP chrome that passes the 400-char floor.
Thresholds live in config (aligned with evals/tests/checks.py Level-1).
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from config import (
    MIN_CHUNK_CHARS,
    MIN_PRINTABLE_RATIO,
    SEVERELY_THIN_CHARS,
    SEVERELY_THIN_MAX_THEMES,
    SEVERELY_THIN_MAX_INSIGHTS,
    MODERATELY_THIN_CHARS,
    MODERATELY_THIN_MAX_THEMES,
    MODERATELY_THIN_MAX_INSIGHTS,
    SHALLOW_MIN_CHARS,
    MIN_UNIQUE_SENTENCES,
    MAX_DUP_PARAGRAPH_RATIO,
    STATIC_MIN_CHARS,
)

logger = logging.getLogger(__name__)

_SENTENCE_SPLIT = re.compile(r"[.!?\n]+")
_PDP_PATH = re.compile(
    r"/(buy|store|cart|checkout|sku|product|p/|dp/|shop)(/|$)",
    re.I,
)
_HUB_PATH = re.compile(
    r"/(news-archive|magazine|press|media|blog/?$|news/?$|articles/?$)",
    re.I,
)
_SHELL_PHRASES = (
    "visit the respective",
    "news archive dating back",
    "quick links",
    "cookie policy",
    "accept all cookies",
)


def printable_ratio(text: str) -> float:
    if not text:
        return 0.0
    ok = sum(1 for c in text if c.isprintable() or c.isspace())
    return ok / len(text)


def classify_url(url: Optional[str]) -> str:
    if not url or url == "manual":
        return "other"
    u = url.lower()
    if "reddit.com" in u:
        return "reddit"
    path = urlparse(url).path or ""
    if _PDP_PATH.search(path) or "/store" in path:
        return "pdp_store"
    if _HUB_PATH.search(path):
        return "hub"
    return "article" if path.count("/") >= 2 and len(path) > 8 else "other"


def dup_paragraph_ratio(text: str) -> float:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if len(p.strip()) >= 40]
    if len(paras) < 2:
        # also check line-level dups for chrome
        lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 30]
        if len(lines) < 2:
            return 0.0
        seen = set()
        dups = 0
        for ln in lines:
            key = ln.lower()
            if key in seen:
                dups += 1
            else:
                seen.add(key)
        return dups / len(lines) if lines else 0.0
    seen = set()
    dups = 0
    for p in paras:
        key = p.lower()
        if key in seen:
            dups += 1
        else:
            seen.add(key)
    return dups / len(paras)


def unique_sentence_count(text: str) -> int:
    parts = [s.strip() for s in _SENTENCE_SPLIT.split(text) if len(s.strip()) >= 20]
    return len(set(p.lower() for p in parts))


def is_shallow_text(text: str, url: Optional[str] = None) -> Tuple[bool, Dict[str, Any]]:
    """
    Detect printable-but-useless chrome (hub shells, PDPs, duplicated nav).
    Returns (is_shallow, metrics).
    """
    chars = len((text or "").strip())
    url_class = classify_url(url)
    dup = dup_paragraph_ratio(text or "")
    uniq = unique_sentence_count(text or "")
    lower = (text or "").lower()
    shell_hit = any(p in lower for p in _SHELL_PHRASES)

    reasons: List[str] = []
    shallow = False

    if url_class in ("pdp_store", "hub") and chars < SHALLOW_MIN_CHARS:
        shallow = True
        reasons.append(f"url_class={url_class} chars={chars}<{SHALLOW_MIN_CHARS}")
    if dup >= MAX_DUP_PARAGRAPH_RATIO and chars < SHALLOW_MIN_CHARS * 2:
        shallow = True
        reasons.append(f"dup_paragraph_ratio={dup:.2f}")
    if uniq < MIN_UNIQUE_SENTENCES and chars < SHALLOW_MIN_CHARS:
        shallow = True
        reasons.append(f"unique_sentences={uniq}<{MIN_UNIQUE_SENTENCES}")
    if shell_hit and chars < SHALLOW_MIN_CHARS:
        shallow = True
        reasons.append("shell_phrase")

    metrics = {
        "url_class": url_class,
        "usable_chars": chars,
        "dup_paragraph_ratio": round(dup, 3),
        "unique_sentence_count": uniq,
        "shallow": shallow,
        "shallow_reasons": reasons,
        "needs_firecrawl": chars < STATIC_MIN_CHARS or shallow,
    }
    return shallow, metrics


def assess_source_text(text: str, url: Optional[str] = None) -> Dict[str, Any]:
    """
    Per-source quality status for Stage 1 scrape chain.
    quality_status: usable | thin | shallow | failed
    """
    cleaned = (text or "").strip()
    ratio = printable_ratio(cleaned)
    chars = len(cleaned)
    shallow, metrics = is_shallow_text(cleaned, url)

    if not cleaned or chars < MIN_CHUNK_CHARS:
        status = "failed" if not cleaned else "thin"
        error_class = "empty" if not cleaned else "tiny"
    elif ratio < MIN_PRINTABLE_RATIO:
        status = "failed"
        error_class = "non_printable"
    elif chars < SEVERELY_THIN_CHARS:
        status = "thin"
        error_class = None
    elif shallow:
        status = "shallow"
        error_class = "shallow"
    else:
        status = "usable"
        error_class = None

    return {
        "quality_status": status,
        "usable_chars": chars,
        "printable_ratio": round(ratio, 3),
        "error_class": error_class,
        **metrics,
        "shallow": status == "shallow" or shallow,
        "gate_ok": status == "usable",
    }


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

    # Aggregate shallow: if most chars come from shallow-classified source text
    joined = "\n\n".join(c.get("text") or "" for c in usable)
    urls = {c.get("source_url") for c in usable if c.get("source_url")}
    url = next(iter(urls), None) if len(urls) == 1 else None
    shallow, shallow_metrics = is_shallow_text(joined, url)

    flagged = (not usable) or (total_chars < SEVERELY_THIN_CHARS) or (
        shallow and total_chars < SHALLOW_MIN_CHARS
    )
    reason = None
    if not usable:
        reason = "no usable chunks after min-length/printable gate"
    elif total_chars < SEVERELY_THIN_CHARS:
        reason = (
            f"severely thin content ({total_chars} < {SEVERELY_THIN_CHARS} chars)"
        )
    elif shallow and total_chars < SHALLOW_MIN_CHARS:
        reason = (
            f"shallow content ({total_chars} chars; "
            f"{', '.join(shallow_metrics.get('shallow_reasons') or ['chrome'])})"
        )

    return {
        "flagged": flagged,
        "reason": reason,
        "usable_chunks": usable,
        "dropped": drops,
        "total_usable_chars": total_chars,
        "n_input_chunks": len(chunks),
        "n_usable_chunks": len(usable),
        "shallow": shallow,
        "shallow_metrics": shallow_metrics,
        "insufficient_source_content": flagged,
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

    claimed = set()
    for th in capped_themes:
        claimed.update(th.get("insight_indices") or [])
    unclaimed = [i for i in range(len(capped_insights)) if i not in claimed]
    if unclaimed and capped_themes:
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
