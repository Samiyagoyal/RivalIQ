"""
Phase 3 binary LLM judges — groundedness, specificity, actionability.

Uses RivalIQ ModelGateway (same as the app). Caches by hash(prompt+inputs)
under evals/results/judge_cache/ so reruns are free.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

EVALS_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = EVALS_ROOT.parent
BACKEND = REPO_ROOT / "backend"
JUDGES_DIR = Path(__file__).resolve().parent
CACHE_DIR = EVALS_ROOT / "results" / "judge_cache"
RESULTS_JSONL = EVALS_ROOT / "results" / "results.jsonl"

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
if str(EVALS_ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(EVALS_ROOT / "tests"))

from checks import load_run  # noqa: E402


def _load_prompt(name: str) -> str:
    path = JUDGES_DIR / f"{name}.md"
    text = path.read_text(encoding="utf-8")
    # Strip markdown fences instructions — keep full file as system guidance
    return text.strip()


def _prompt_hash(judge: str) -> str:
    return hashlib.sha256(_load_prompt(judge).encode("utf-8")).hexdigest()[:16]


def _cache_key(judge: str, payload: dict) -> str:
    # Include prompt hash so prompt tweaks invalidate stale cache entries
    blob = json.dumps(
        {"judge": judge, "prompt": _prompt_hash(judge), "payload": payload},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _cache_get(key: str) -> Optional[dict]:
    p = CACHE_DIR / f"{key}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _cache_set(key: str, value: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (CACHE_DIR / f"{key}.json").write_text(
        json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _parse_verdict(text: str) -> dict:
    start = text.find("{")
    end = text.rfind("}") + 1
    if start < 0 or end <= start:
        return {"verdict": "FAIL", "critique": f"unparseable judge output: {text[:120]}"}
    try:
        obj = json.loads(text[start:end])
    except json.JSONDecodeError:
        return {"verdict": "FAIL", "critique": f"invalid JSON from judge: {text[:120]}"}
    verdict = str(obj.get("verdict", "FAIL")).upper()
    if verdict not in ("PASS", "FAIL"):
        verdict = "FAIL"
    return {"verdict": verdict, "critique": obj.get("critique") or ""}


def append_result(row: dict) -> None:
    RESULTS_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with RESULTS_JSONL.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


async def _judge_once(judge_name: str, user_block: str, payload_for_cache: dict) -> dict:
    key = _cache_key(judge_name, payload_for_cache)
    cached = _cache_get(key)
    if cached:
        cached = dict(cached)
        cached["cached"] = True
        return cached

    from integrations.model_gateway import get_model_gateway

    prompt_doc = _load_prompt(judge_name)
    full = f"{prompt_doc}\n\n---\n\nINPUT:\n{user_block}\n"
    gateway = get_model_gateway()
    raw = await gateway.chat(full, max_tokens=512)
    parsed = _parse_verdict(raw)
    out = {
        "judge": judge_name,
        "verdict": parsed["verdict"],
        "critique": parsed["critique"],
        "raw": raw[:2000],
        "cached": False,
        "cache_key": key,
    }
    _cache_set(key, out)
    return out


def _best_source_for_claim(claim: str, quote: str, chunk_texts: list[str], all_chunks: list[dict]) -> str:
    """
    Prefer the smallest coherent chunk that actually contains the quote/claim cues.
    Avoid truncating a multi-chunk blob before the supporting span (run_04 failure mode).
    """
    needles = []
    q = (quote or "").strip()
    if len(q) >= 12:
        needles.append(q[:80].lower())
    # distinctive tokens from claim (numbers, product-ish words)
    for tok in re.findall(r"\b(?:\d+-?\w*|[A-Z][A-Za-z0-9+]{2,})\b", claim):
        if len(tok) >= 3:
            needles.append(tok.lower())
    candidates = list(chunk_texts)
    if not candidates:
        candidates = [c.get("text") or "" for c in all_chunks]

    scored = []
    for t in candidates:
        tl = t.lower()
        score = sum(1 for n in needles if n and n in tl)
        scored.append((score, len(t), t))
    scored.sort(key=lambda x: (-x[0], x[1]))
    if scored and scored[0][0] > 0:
        # take top matching chunk(s) only (max 2), not the whole corpus
        top = [t for s, _l, t in scored[:2] if s > 0]
        return "\n\n".join(top)[:6000]
    return "\n\n".join(candidates)[:6000]


def extract_groundedness_pairs(data: dict) -> list[dict]:
    """
    Deterministic (claim, source_text) pairs from structured citations / insights.
    """
    pairs: list[dict] = []
    chunks_by_id = {c.get("chunk_id"): c for c in data["chunks"] if c.get("chunk_id")}
    art = data.get("artifact") or {}
    citations = art.get("citations") or []
    if isinstance(citations, str):
        try:
            citations = json.loads(citations)
        except json.JSONDecodeError:
            citations = []

    for i, cit in enumerate(citations):
        claim = (cit.get("claim_text") or cit.get("quote") or "").strip()
        if len(claim) < 12:
            continue
        texts = []
        for cid in cit.get("chunk_ids") or []:
            ch = chunks_by_id.get(cid)
            if ch:
                texts.append(ch.get("text") or "")
        if not texts and cit.get("quote"):
            # fall back to matching insight chunks
            iid = cit.get("insight_id")
            for ins in data["insights"]:
                if ins.get("insight_id") == iid:
                    for cid in ins.get("chunk_ids") or []:
                        ch = chunks_by_id.get(cid)
                        if ch:
                            texts.append(ch.get("text") or "")
        source = _best_source_for_claim(
            claim, cit.get("quote") or "", texts, data["chunks"]
        )
        if not source.strip():
            source = (cit.get("quote") or "")[:2000]
        pairs.append({
            "pair_id": f"cit_{i}",
            "claim": claim,
            "source_text": source,
            "insight_id": cit.get("insight_id"),
        })

    # If no citations (e.g. SWOT), use insights as claims
    if not pairs:
        for ins in data["insights"]:
            claim = (ins.get("text") or "").strip()
            if len(claim) < 12:
                continue
            texts = []
            for cid in ins.get("chunk_ids") or []:
                ch = chunks_by_id.get(cid)
                if ch:
                    texts.append(ch.get("text") or "")
            pairs.append({
                "pair_id": ins.get("insight_id") or claim[:24],
                "claim": claim,
                "source_text": _best_source_for_claim(
                    claim, ins.get("quote") or "", texts, data["chunks"]
                ),
                "insight_id": ins.get("insight_id"),
            })

    # SWOT bullets as claims against all chunks
    if (art.get("artifact_type") == "swot") and (art.get("swot") or (art.get("report") or {}).get("swot")):
        swot = art.get("swot") or (art.get("report") or {}).get("swot") or {}
        all_text = "\n\n".join(c.get("text") or "" for c in data["chunks"])[:8000]
        for bucket in ("strengths", "weaknesses", "opportunities", "threats"):
            for j, bullet in enumerate(swot.get(bucket) or []):
                if len(str(bullet)) < 12:
                    continue
                pairs.append({
                    "pair_id": f"swot_{bucket}_{j}",
                    "claim": str(bullet),
                    "source_text": all_text,
                    "insight_id": None,
                })
    return pairs


async def run_groundedness(data: dict, limit: Optional[int] = None) -> dict:
    pairs = extract_groundedness_pairs(data)
    if limit is not None:
        pairs = pairs[:limit]
    results = []
    for p in pairs:
        user = f"CLAIM:\n{p['claim']}\n\nSOURCE TEXT:\n{p['source_text'][:5000]}\n"
        judged = await _judge_once(
            "groundedness",
            user,
            {"claim": p["claim"], "source_text": p["source_text"][:4000]},
        )
        results.append({**p, **judged})

    n = len(results) or 1
    n_pass = sum(1 for r in results if r["verdict"] == "PASS")
    summary = {
        "run_id": data["run_id"],
        "judge": "groundedness",
        "n_claims": len(results),
        "n_pass": n_pass,
        "pass_rate": round(n_pass / n, 3),
        "failing": [
            {"pair_id": r["pair_id"], "claim": r["claim"][:160], "critique": r["critique"]}
            for r in results if r["verdict"] == "FAIL"
        ],
    }
    append_result({
        "ts": datetime.now(timezone.utc).isoformat(),
        "metric": "judge.groundedness.pass_rate",
        "value": summary["pass_rate"],
        "n": summary["n_claims"],
        "run_id": data["run_id"],
        "extra": {"n_pass": n_pass, "failing_count": len(summary["failing"])},
    })
    return {"summary": summary, "results": results}


async def run_specificity(data: dict) -> dict:
    results = []
    for t in data["themes"]:
        evidence = []
        for idx in t.get("insight_indices") or []:
            if isinstance(idx, int) and 0 <= idx < len(data["insights"]):
                ins = data["insights"][idx]
                evidence.append(f"- {ins.get('text')} | quote: {ins.get('quote')}")
        # also by theme_id
        tid = t.get("theme_id")
        if tid:
            for ins in data["insights"]:
                if ins.get("theme_id") == tid:
                    evidence.append(f"- {ins.get('text')} | quote: {ins.get('quote')}")
        user = (
            f"COMPETITOR THEME NAME: {t.get('name')}\n"
            f"DESCRIPTION: {t.get('description')}\n"
            f"EVIDENCE SNIPPETS:\n" + ("\n".join(evidence[:8]) or "(none)")
        )
        judged = await _judge_once(
            "specificity",
            user,
            {"name": t.get("name"), "description": t.get("description"), "evidence": evidence[:8]},
        )
        results.append({"theme_id": tid, "theme_name": t.get("name"), **judged})

    n = len(results) or 1
    n_pass = sum(1 for r in results if r["verdict"] == "PASS")
    summary = {
        "run_id": data["run_id"],
        "judge": "specificity",
        "n": len(results),
        "n_pass": n_pass,
        "pass_rate": round(n_pass / n, 3),
        "failing": [
            {"theme": r["theme_name"], "critique": r["critique"]}
            for r in results if r["verdict"] == "FAIL"
        ],
    }
    append_result({
        "ts": datetime.now(timezone.utc).isoformat(),
        "metric": "judge.specificity.pass_rate",
        "value": summary["pass_rate"],
        "n": summary["n"],
        "run_id": data["run_id"],
    })
    return {"summary": summary, "results": results}


async def run_actionability(data: dict) -> dict:
    """Judge artifact + each theme differentiation_move (more units for alignment)."""
    results: list[dict] = []
    art = data.get("artifact") or {}
    content = art.get("content") or ""
    if isinstance(content, dict):
        content = json.dumps(content)
    moves = [
        f"- {t.get('name')}: {t.get('differentiation_move')}"
        for t in data["themes"] if t.get("differentiation_move")
    ]
    user = (
        f"ARTIFACT TYPE: {art.get('artifact_type')}\n"
        f"THEME: {art.get('theme_name')}\n\n"
        f"ARTIFACT:\n{str(content)[:4500]}\n\n"
        f"THEME DIFFERENTIATION MOVES:\n" + ("\n".join(moves) or "(none)")
    )
    art_judged = await _judge_once(
        "actionability",
        user,
        {
            "unit": "artifact",
            "artifact_type": art.get("artifact_type"),
            "theme_name": art.get("theme_name"),
            "content": str(content)[:4000],
            "moves": moves,
        },
    )
    results.append({
        "unit_id": "artifact",
        "unit_type": "artifact",
        "text": art.get("artifact_type") or "artifact",
        **art_judged,
    })

    for t in data["themes"]:
        move = (t.get("differentiation_move") or "").strip()
        if len(move) < 12:
            continue
        tid = t.get("theme_id") or t.get("name") or "theme"
        theme_user = (
            f"UNIT: theme differentiation move\n"
            f"THEME NAME: {t.get('name')}\n"
            f"THEME DESCRIPTION: {(t.get('description') or '')[:800]}\n\n"
            f"DIFFERENTIATION MOVE:\n{move}\n"
        )
        judged = await _judge_once(
            "actionability",
            theme_user,
            {
                "unit": "theme_move",
                "theme_id": tid,
                "name": t.get("name"),
                "move": move[:1500],
            },
        )
        results.append({
            "unit_id": tid,
            "unit_type": "theme_move",
            "text": f"{t.get('name')}: {move}"[:500],
            "theme_name": t.get("name"),
            **judged,
        })

    n = len(results) or 1
    n_pass = sum(1 for r in results if r["verdict"] == "PASS")
    summary = {
        "run_id": data["run_id"],
        "judge": "actionability",
        "n": len(results),
        "n_pass": n_pass,
        "pass_rate": round(n_pass / n, 3),
        # backward-compat: artifact-level verdict
        "verdict": art_judged["verdict"],
        "critique": art_judged["critique"],
        "failing": [
            {"unit_id": r["unit_id"], "text": r["text"][:80], "critique": r["critique"]}
            for r in results if r["verdict"] == "FAIL"
        ],
    }
    append_result({
        "ts": datetime.now(timezone.utc).isoformat(),
        "metric": "judge.actionability.pass_rate",
        "value": summary["pass_rate"],
        "n": summary["n"],
        "run_id": data["run_id"],
        "extra": {"artifact_verdict": art_judged["verdict"]},
    })
    return {"summary": summary, "results": results, "result": art_judged}


async def run_all_for_fixture(run_dir: Path, judges: list[str], claim_limit: Optional[int] = None) -> dict:
    data = load_run(run_dir)
    out: dict[str, Any] = {"run_id": data["run_id"]}
    if "groundedness" in judges:
        out["groundedness"] = await run_groundedness(data, limit=claim_limit)
    if "specificity" in judges:
        out["specificity"] = await run_specificity(data)
    if "actionability" in judges:
        out["actionability"] = await run_actionability(data)
    return out
