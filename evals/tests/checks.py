"""
Deterministic Level-1 checks for RivalIQ eval fixtures.

Each function returns a list of violation strings (empty = pass).
Reusable later at runtime for retries (Phase 6).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

# ── Thresholds (taxonomy-driven; tune as product hardens) ─────
MIN_CHUNK_CHARS = 40
MIN_PRINTABLE_RATIO = 0.85
# Below this total chunk text → "severely thin"
SEVERELY_THIN_CHARS = 400
SEVERELY_THIN_MAX_THEMES = 2
SEVERELY_THIN_MAX_INSIGHTS = 3
# Below this → "moderately thin" (run_09/10 style)
MODERATELY_THIN_CHARS = 2500
MODERATELY_THIN_MAX_THEMES = 3
MODERATELY_THIN_MAX_INSIGHTS = 5
# If an insight cites this many chunks on a multi-chunk run, flag over-broad
OVERBROAD_CHUNK_FRACTION = 0.99  # effectively "all chunks" when count matches

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")


def load_run(run_dir: Path) -> dict[str, Any]:
    def j(name: str):
        p = run_dir / name
        if not p.exists():
            return None
        return json.loads(p.read_text(encoding="utf-8"))

    chunks_payload = j("chunks.json") or {}
    insights_payload = j("insights.json") or {}
    artifact = j("artifact.json") or {}
    scores = j("scores.json") or {}
    meta = j("meta.json") or {}
    inp = j("input.json") or {}

    return {
        "run_id": run_dir.name,
        "meta": meta,
        "input": inp,
        "chunks": chunks_payload.get("chunks") or [],
        "sources": chunks_payload.get("sources") or [],
        "errors": chunks_payload.get("errors") or [],
        "insights": insights_payload.get("insights") or [],
        "themes": insights_payload.get("themes") or [],
        "chunk_ids_top": insights_payload.get("chunk_ids") or [],
        "artifact": artifact,
        "scores": scores,
    }


def _printable_ratio(text: str) -> float:
    if not text:
        return 0.0
    ok = sum(1 for c in text if c.isprintable() or c.isspace())
    return ok / len(text)


def _norm(s: str) -> str:
    s = (s or "").strip().lower()
    for a, b in (
        ("\u201c", '"'), ("\u201d", '"'), ("\u2018", "'"), ("\u2019", "'"),
        ("\u2026", "..."), ("\u2014", "-"), ("\u2013", "-"),
    ):
        s = s.replace(a, b)
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _quote_supported_by_text(quote: str, text: str) -> bool:
    """True if quote (or a substantial contiguous fragment) appears in text."""
    nq = _norm(quote)
    nt = _norm(text)
    if not nq or not nt:
        return False
    if nq in nt:
        return True
    # try leading / middle windows (LLM quotes often trim)
    if len(nq) >= 24:
        for start in (0, len(nq) // 4, len(nq) // 3):
            frag = nq[start : start + 48]
            if len(frag) >= 20 and frag in nt:
                return True
    # word overlap fallback for lightly paraphrased quotes
    q_words = [w for w in nq.split() if len(w) > 2]
    if len(q_words) >= 5:
        hits = sum(1 for w in q_words if w in nt)
        if hits / len(q_words) >= 0.7:
            return True
    return False


def total_chunk_chars(data: dict) -> int:
    return sum(len(c.get("text") or "") for c in data["chunks"])


# ── Collector ─────────────────────────────────────────────────

def check_collector_chunk_schema(data: dict) -> list[str]:
    v: list[str] = []
    for i, c in enumerate(data["chunks"]):
        if not c.get("chunk_id"):
            v.append(f"chunk[{i}] missing chunk_id")
        if not c.get("source_url"):
            v.append(f"chunk[{i}] missing source_url")
        if not c.get("fetched_at"):
            v.append(f"chunk[{i}] missing fetched_at")
        text = c.get("text") or ""
        if len(text) < MIN_CHUNK_CHARS:
            v.append(
                f"chunk[{i}] ({c.get('chunk_id')}) too short "
                f"({len(text)} < {MIN_CHUNK_CHARS})"
            )
        ratio = _printable_ratio(text)
        if text and ratio < MIN_PRINTABLE_RATIO:
            v.append(
                f"chunk[{i}] ({c.get('chunk_id')}) low printable ratio "
                f"({ratio:.2f} < {MIN_PRINTABLE_RATIO})"
            )
    return v


def check_collector_no_obvious_pii(data: dict) -> list[str]:
    v: list[str] = []
    for i, c in enumerate(data["chunks"]):
        text = c.get("text") or ""
        if EMAIL_RE.search(text):
            v.append(f"chunk[{i}] may contain email (PII)")
        # phones are noisy on marketing pages; keep soft — only flag many hits
        phones = PHONE_RE.findall(text)
        if len(phones) >= 3:
            v.append(f"chunk[{i}] many phone-like strings ({len(phones)})")
    return v


def check_thin_content_no_confident_artifact(data: dict) -> list[str]:
    """
    Taxonomy: thin/failed scrape should not yield a long confident artifact.
    """
    v: list[str] = []
    chars = total_chunk_chars(data)
    art = data.get("artifact") or {}
    content = art.get("content") or ""
    if isinstance(content, dict):
        content = json.dumps(content)
    content_len = len(str(content))

    severely_thin = chars < SEVERELY_THIN_CHARS or not data["chunks"]
    # Hand-built / demo fixtures can be short-but-dense; require very short input
    if severely_thin and chars < 250 and content_len > 400:
        v.append(
            f"artifact length {content_len} despite thin/empty chunks "
            f"(total_chunk_chars={chars})"
        )
    elif severely_thin and chars < SEVERELY_THIN_CHARS and content_len > 1500:
        # Long battlecard on <400 chars of source is the Adidas/Apple failure mode
        v.append(
            f"artifact length {content_len} despite thin/empty chunks "
            f"(total_chunk_chars={chars})"
        )
    return v


# ── Clusterer ─────────────────────────────────────────────────

def check_insight_chunk_ids_resolve(data: dict) -> list[str]:
    v: list[str] = []
    known = {c.get("chunk_id") for c in data["chunks"] if c.get("chunk_id")}
    for ins in data["insights"]:
        iid = ins.get("insight_id") or "?"
        for cid in ins.get("chunk_ids") or []:
            if cid not in known:
                v.append(f"insight {iid} references missing chunk_id {cid}")
    return v


def check_quote_in_cited_chunks(data: dict) -> list[str]:
    """Citation specificity: insight quote should appear in at least one cited chunk."""
    v: list[str] = []
    by_id = {c.get("chunk_id"): c for c in data["chunks"] if c.get("chunk_id")}
    for ins in data["insights"]:
        quote = (ins.get("quote") or "").strip()
        if len(quote) < 12:
            continue
        cids = ins.get("chunk_ids") or []
        if not cids:
            v.append(f"insight {ins.get('insight_id')} has quote but no chunk_ids")
            continue
        found = False
        for cid in cids:
            ch = by_id.get(cid)
            if not ch:
                continue
            if _quote_supported_by_text(quote, ch.get("text") or ""):
                found = True
                break
        if not found:
            v.append(
                f"insight {ins.get('insight_id')} quote not found in cited chunks"
            )
    return v


def check_overbroad_chunk_attribution(data: dict) -> list[str]:
    """Taxonomy: each theme/insight evidenced by all chunks — hard to locate source."""
    v: list[str] = []
    n_chunks = len(data["chunks"])
    if n_chunks < 3:
        return v
    for ins in data["insights"]:
        cids = ins.get("chunk_ids") or []
        if len(cids) >= n_chunks * OVERBROAD_CHUNK_FRACTION:
            v.append(
                f"insight {ins.get('insight_id')} cites all {len(cids)}/{n_chunks} chunks"
            )
    return v


def check_thin_input_theme_insight_caps(data: dict) -> list[str]:
    """Taxonomy: unnecessary themes from very little information."""
    v: list[str] = []
    chars = total_chunk_chars(data)
    n_th = len(data["themes"])
    n_ins = len(data["insights"])

    if chars < SEVERELY_THIN_CHARS:
        if n_th > SEVERELY_THIN_MAX_THEMES:
            v.append(
                f"severely thin ({chars} chars) but {n_th} themes "
                f"(max {SEVERELY_THIN_MAX_THEMES})"
            )
        if n_ins > SEVERELY_THIN_MAX_INSIGHTS:
            v.append(
                f"severely thin ({chars} chars) but {n_ins} insights "
                f"(max {SEVERELY_THIN_MAX_INSIGHTS})"
            )
    elif chars < MODERATELY_THIN_CHARS:
        if n_th > MODERATELY_THIN_MAX_THEMES:
            v.append(
                f"moderately thin ({chars} chars) but {n_th} themes "
                f"(max {MODERATELY_THIN_MAX_THEMES})"
            )
        if n_ins > MODERATELY_THIN_MAX_INSIGHTS:
            v.append(
                f"moderately thin ({chars} chars) but {n_ins} insights "
                f"(max {MODERATELY_THIN_MAX_INSIGHTS})"
            )
    return v


def check_theme_insight_index_bounds(data: dict) -> list[str]:
    v: list[str] = []
    n = len(data["insights"])
    for t in data["themes"]:
        for idx in t.get("insight_indices") or []:
            if not isinstance(idx, int) or idx < 0 or idx >= n:
                v.append(
                    f"theme {t.get('theme_id') or t.get('name')} "
                    f"bad insight_indices entry {idx}"
                )
    return v


# ── Writer ────────────────────────────────────────────────────

def check_artifact_basic(data: dict) -> list[str]:
    v: list[str] = []
    art = data.get("artifact") or {}
    if not art:
        return ["missing artifact.json"]
    if not art.get("artifact_type"):
        v.append("artifact missing artifact_type")
    content = art.get("content")
    if content is None or (isinstance(content, str) and len(content.strip()) < 20):
        # SWOT may store structured report
        if not art.get("swot") and not art.get("report"):
            v.append("artifact missing content/swot/report")
    return v


def check_citations_resolve(data: dict) -> list[str]:
    v: list[str] = []
    art = data.get("artifact") or {}
    citations = art.get("citations") or []
    if isinstance(citations, str):
        try:
            citations = json.loads(citations)
        except json.JSONDecodeError:
            return ["citations JSON invalid"]
    if art.get("artifact_type") == "swot":
        return v  # report path often has empty citations list
    if not citations:
        return v  # messaging may still cite inline; don't hard-fail empty list yet

    insight_ids = {i.get("insight_id") for i in data["insights"] if i.get("insight_id")}
    chunk_ids = {c.get("chunk_id") for c in data["chunks"] if c.get("chunk_id")}
    for i, cit in enumerate(citations):
        iid = cit.get("insight_id")
        if iid and iid not in insight_ids:
            v.append(f"citation[{i}] insight_id {iid} not in insights")
        for cid in cit.get("chunk_ids") or []:
            if cid not in chunk_ids:
                v.append(f"citation[{i}] chunk_id {cid} not in chunks")
        quote = (cit.get("quote") or "").strip()
        if len(quote) >= 12:
            texts = []
            for cid in cit.get("chunk_ids") or []:
                ch = next((c for c in data["chunks"] if c.get("chunk_id") == cid), None)
                if ch:
                    texts.append(ch.get("text") or "")
            if not texts:
                texts = [c.get("text") or "" for c in data["chunks"]]
            ok = any(_quote_supported_by_text(quote, t) for t in texts)
            if not ok:
                v.append(f"citation[{i}] quote not found in cited chunks")
    return v


# ── Evaluator ─────────────────────────────────────────────────

def check_scores_shape(data: dict) -> list[str]:
    """When scores are present (non-null overall), validate ranges."""
    v: list[str] = []
    sc = data.get("scores") or {}
    if not sc:
        return ["missing scores.json"]
    # SWOT report path intentionally leaves overall null
    if sc.get("overall_score") is None and (data.get("artifact") or {}).get("artifact_type") == "swot":
        return v

    keys = [
        "relevance", "evidence_coverage", "hallucination_risk",
        "actionability", "freshness", "overall_score",
    ]
    for k in keys:
        if k not in sc:
            v.append(f"scores missing {k}")
            continue
        val = sc.get(k)
        if val is None:
            v.append(f"scores.{k} is null")
            continue
        try:
            f = float(val)
        except (TypeError, ValueError):
            v.append(f"scores.{k} not numeric: {val!r}")
            continue
        if not 0.0 <= f <= 1.0:
            v.append(f"scores.{k}={f} out of range")
    if "flagged" not in sc:
        v.append("scores missing flagged")
    return v
