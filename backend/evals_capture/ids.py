"""Stable IDs for chunks, insights, themes — required for groundedness checks."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def _slug(text: str, n: int = 8) -> str:
    h = hashlib.sha1(text.encode("utf-8")).hexdigest()
    return h[:n]


def new_run_id(competitor_name: str = "run") -> str:
    safe = re.sub(r"[^a-z0-9]+", "_", competitor_name.lower()).strip("_")[:24] or "run"
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{safe}_{ts}"


def assign_chunk_ids(
    texts: List[str],
    *,
    source_url: str,
    fetched_at: Optional[str] = None,
    run_id: str = "run",
    start_index: int = 0,
) -> List[Dict[str, Any]]:
    """Turn plain chunk strings into structured chunk records."""
    fetched = fetched_at or datetime.now(timezone.utc).isoformat()
    out: List[Dict[str, Any]] = []
    for i, text in enumerate(texts):
        idx = start_index + i
        out.append({
            "chunk_id": f"chk_{run_id}_{idx:04d}_{_slug(text)}",
            "text": text,
            "source_url": source_url,
            "fetched_at": fetched,
            "index": idx,
        })
    return out


def assign_insight_theme_ids(
    insights: List[Dict[str, Any]],
    themes: List[Dict[str, Any]],
    *,
    chunk_ids: Optional[List[str]] = None,
    run_id: str = "run",
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Ensure every insight has insight_id + chunk_ids[], every theme has theme_id,
    and insights get theme_id from the first theme that claims them.
    """
    # Do NOT default every insight to all chunks (over-broad citation bug).
    # Prefer explicit chunk_ids / evidence; fall back to empty list.
    _ = chunk_ids  # retained for API compat; unused as default attribution
    enriched_insights: List[Dict[str, Any]] = []
    for i, raw in enumerate(insights):
        ins = dict(raw)
        if not ins.get("insight_id"):
            seed = ins.get("text") or ins.get("quote") or str(i)
            ins["insight_id"] = f"ins_{run_id}_{i:04d}_{_slug(seed)}"
        # Derive chunk_ids from evidence when present
        evidence = ins.get("evidence") or []
        if evidence and (not ins.get("chunk_ids")):
            ins["chunk_ids"] = [
                e.get("chunk_id") for e in evidence if e.get("chunk_id")
            ][:3]
        if "chunk_ids" not in ins or ins["chunk_ids"] is None:
            ins["chunk_ids"] = []
        enriched_insights.append(ins)

    enriched_themes: List[Dict[str, Any]] = []
    for i, raw in enumerate(themes):
        th = dict(raw)
        if not th.get("theme_id"):
            seed = th.get("name") or str(i)
            th["theme_id"] = f"thm_{run_id}_{i:04d}_{_slug(seed)}"
        enriched_themes.append(th)

    # Map insight → primary theme
    claimed: set[int] = set()
    for th in enriched_themes:
        for idx in th.get("insight_indices") or []:
            if isinstance(idx, int) and 0 <= idx < len(enriched_insights) and idx not in claimed:
                enriched_insights[idx]["theme_id"] = th["theme_id"]
                claimed.add(idx)

    for i, ins in enumerate(enriched_insights):
        if "theme_id" not in ins:
            ins["theme_id"] = None

    return enriched_insights, enriched_themes


def prompt_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]