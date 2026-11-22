"""
Post-extract / post-writer citation validator.

Drops evidence whose quote is not found in the cited chunk text
(normalized whitespace/case). Drops or flags insights with no remaining evidence.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def _norm(s: str) -> str:
    s = (s or "").strip().lower()
    for a, b in (
        ("\u201c", '"'), ("\u201d", '"'), ("\u2018", "'"), ("\u2019", "'"),
        ("\u2026", "..."), ("\u2014", "-"), ("\u2013", "-"),
    ):
        s = s.replace(a, b)
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def quote_in_text(quote: str, text: str) -> bool:
    nq = _norm(quote)
    nt = _norm(text)
    if not nq or not nt:
        return False
    if nq in nt:
        return True
    if len(nq) >= 24:
        for start in (0, len(nq) // 4, len(nq) // 3):
            frag = nq[start : start + 48]
            if len(frag) >= 20 and frag in nt:
                return True
    return False


def validate_insights(
    insights: List[Dict[str, Any]],
    chunks: List[Dict[str, Any]],
    *,
    drop_empty: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Validate evidence / quotes against chunk text.
    Returns (kept_insights, stats).
    """
    by_id = {c.get("chunk_id"): c for c in chunks if c.get("chunk_id")}
    kept: List[Dict[str, Any]] = []
    dropped_evidence = 0
    dropped_insights = 0
    flagged_insights = 0

    for ins in insights:
        evidence = list(ins.get("evidence") or [])
        # Synthesize evidence from quote + chunk_ids if missing
        if not evidence:
            quote = (ins.get("quote") or "").strip()
            for cid in ins.get("chunk_ids") or []:
                if quote:
                    evidence.append({
                        "chunk_id": cid,
                        "url": ins.get("source_url") or (
                            (by_id.get(cid) or {}).get("source_url")
                        ),
                        "quote": quote,
                    })

        valid_ev: List[Dict[str, Any]] = []
        for ev in evidence[:3]:
            cid = ev.get("chunk_id")
            quote = (ev.get("quote") or "").strip()
            ch = by_id.get(cid) if cid else None
            if not quote or not ch:
                dropped_evidence += 1
                logger.info(
                    "citation_validator: drop evidence missing quote/chunk "
                    f"(insight={ins.get('insight_id')} chunk={cid})"
                )
                continue
            if not quote_in_text(quote, ch.get("text") or ""):
                dropped_evidence += 1
                logger.info(
                    "citation_validator: drop evidence quote not in chunk "
                    f"(insight={ins.get('insight_id')} chunk={cid} "
                    f"quote={quote[:60]!r})"
                )
                continue
            if not ev.get("url"):
                ev = dict(ev)
                ev["url"] = ch.get("source_url") or ins.get("source_url")
            valid_ev.append(ev)

        # Cap 1–3
        valid_ev = valid_ev[:3]
        out = dict(ins)
        out["evidence"] = valid_ev
        out["chunk_ids"] = [e["chunk_id"] for e in valid_ev if e.get("chunk_id")]
        if valid_ev:
            out["quote"] = valid_ev[0].get("quote") or out.get("quote")
            if valid_ev[0].get("url"):
                out["source_url"] = valid_ev[0]["url"]
            kept.append(out)
        elif drop_empty:
            dropped_insights += 1
            logger.info(
                "citation_validator: drop insight with no valid evidence "
                f"({ins.get('insight_id') or ins.get('text', '')[:60]})"
            )
        else:
            out["flagged"] = True
            out["flag_reason"] = "no valid verbatim evidence"
            flagged_insights += 1
            kept.append(out)

    stats = {
        "dropped_evidence": dropped_evidence,
        "dropped_insights": dropped_insights,
        "flagged_insights": flagged_insights,
        "kept_insights": len(kept),
        "input_insights": len(insights),
    }
    logger.info(f"citation_validator: {stats}")
    return kept, stats


def validate_artifact_citations(
    citations: List[Dict[str, Any]],
    chunks: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], int]:
    """Filter artifact citation list; return (kept, n_dropped)."""
    by_id = {c.get("chunk_id"): c for c in chunks if c.get("chunk_id")}
    kept = []
    dropped = 0
    for cit in citations:
        quote = (cit.get("quote") or cit.get("claim_text") or "").strip()
        cids = cit.get("chunk_ids") or []
        ok = False
        for cid in cids:
            ch = by_id.get(cid)
            if ch and quote and quote_in_text(quote, ch.get("text") or ""):
                ok = True
                break
        if ok or (not quote and not cids):
            if ok or not quote:
                kept.append(cit)
            else:
                dropped += 1
        else:
            dropped += 1
            logger.info(
                f"citation_validator: drop artifact citation quote not in chunks "
                f"({quote[:60]!r})"
            )
    return kept, dropped
