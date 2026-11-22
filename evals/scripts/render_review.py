#!/usr/bin/env python3
"""
Phase 1 — render fixture runs as review HTML for error analysis.

Usage:
  python evals/scripts/render_review.py
  python evals/scripts/render_review.py --run-id run_02
  python evals/scripts/render_review.py --fixtures-dir evals/fixtures --out-dir evals/review

Opens: evals/review/index.html
"""
from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURES = ROOT / "evals" / "fixtures"
DEFAULT_OUT = ROOT / "evals" / "review"

INS_ID_RE = re.compile(r"ins_[a-zA-Z0-9_]+")
CHK_ID_RE = re.compile(r"chk_[a-zA-Z0-9_]+")


def _load_json(path: Path):
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _esc(s) -> str:
    return html.escape("" if s is None else str(s))


def _truncate(s: str, n: int = 400) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def list_run_dirs(fixtures_dir: Path) -> list[Path]:
    runs = []
    for p in sorted(fixtures_dir.iterdir()):
        if not p.is_dir():
            continue
        # Prefer dirs that look like captured runs (have meta or insights)
        if (p / "meta.json").exists() or (p / "insights.json").exists():
            runs.append(p)
    return runs


def load_run(run_dir: Path) -> dict:
    meta = _load_json(run_dir / "meta.json") or {}
    inp = _load_json(run_dir / "input.json") or {}
    chunks_payload = _load_json(run_dir / "chunks.json") or {}
    insights_payload = _load_json(run_dir / "insights.json") or {}
    artifact = _load_json(run_dir / "artifact.json") or {}
    scores = _load_json(run_dir / "scores.json") or {}

    chunks = chunks_payload.get("chunks") or []
    sources = chunks_payload.get("sources") or []
    errors = chunks_payload.get("errors") or []
    insights = insights_payload.get("insights") or []
    themes = insights_payload.get("themes") or []

    chunk_by_id = {c.get("chunk_id"): c for c in chunks if c.get("chunk_id")}
    insight_by_id = {i.get("insight_id"): i for i in insights if i.get("insight_id")}

    competitor = meta.get("competitor") or inp.get("competitor") or {}
    return {
        "run_id": run_dir.name,
        "meta": meta,
        "input": inp,
        "chunks": chunks,
        "sources": sources,
        "errors": errors,
        "insights": insights,
        "themes": themes,
        "artifact": artifact,
        "scores": scores,
        "chunk_by_id": chunk_by_id,
        "insight_by_id": insight_by_id,
        "competitor": competitor,
    }


def _linkify_ids(text: str) -> str:
    """Escape text then turn insight/chunk IDs into in-page anchors."""
    escaped = _esc(text)

    def ins_sub(m: re.Match) -> str:
        iid = m.group(0)
        return f'<a class="cite" href="#insight-{_esc(iid)}" title="Jump to insight">{_esc(iid)}</a>'

    def chk_sub(m: re.Match) -> str:
        cid = m.group(0)
        return f'<a class="cite" href="#chunk-{_esc(cid)}" title="Jump to chunk">{_esc(cid)}</a>'

    escaped = INS_ID_RE.sub(ins_sub, escaped)
    escaped = CHK_ID_RE.sub(chk_sub, escaped)
    return escaped


def _render_scores(scores: dict) -> str:
    if not scores:
        return "<p class='muted'>No scores.json</p>"
    keys = [
        "overall_score", "relevance", "evidence_coverage",
        "hallucination_risk", "actionability", "freshness",
    ]
    cells = []
    for k in keys:
        v = scores.get(k)
        cells.append(
            f"<div class='score-cell'><div class='score-label'>{_esc(k)}</div>"
            f"<div class='score-val'>{_esc(v if v is not None else '—')}</div></div>"
        )
    flagged = scores.get("flagged")
    reason = scores.get("flag_reason")
    flag_html = (
        f"<p><strong>Flagged:</strong> {_esc(flagged)}"
        + (f" — {_esc(reason)}" if reason else "")
        + "</p>"
    )
    return f"<div class='score-grid'>{''.join(cells)}</div>{flag_html}"


def _render_sources(data: dict) -> str:
    parts = []
    urls = data["meta"].get("urls") or data["input"].get("urls") or []
    raw_n = data["meta"].get("raw_text_count")
    if raw_n is None:
        raw_n = len(data["input"].get("raw_texts") or [])
    parts.append(f"<p><strong>URLs requested:</strong> {len(urls)} · <strong>raw/PDF texts:</strong> {raw_n}</p>")
    if urls:
        parts.append("<ul>" + "".join(f"<li><a href='{_esc(u)}' target='_blank' rel='noopener'>{_esc(u)}</a></li>" for u in urls) + "</ul>")
    if data["errors"]:
        parts.append("<div class='warn'><strong>Collector errors</strong><ul>"
                     + "".join(f"<li>{_esc(e)}</li>" for e in data["errors"])
                     + "</ul></div>")
    for i, src in enumerate(data["sources"]):
        url = src.get("url") or "(no url)"
        st = src.get("source_type") or "?"
        preview = _truncate(src.get("raw_content") or "", 500)
        parts.append(
            f"<details class='card'><summary>Source {i+1}: {_esc(st)} — {_esc(url)}</summary>"
            f"<pre class='blob'>{_esc(preview)}</pre></details>"
        )
    if not data["sources"] and not urls:
        parts.append("<p class='muted'>No sources captured.</p>")
    return "\n".join(parts)


def _render_chunks(data: dict) -> str:
    if not data["chunks"]:
        return "<p class='muted'>No chunks.</p>"
    parts = []
    for c in data["chunks"]:
        cid = c.get("chunk_id") or f"idx-{c.get('index')}"
        url = c.get("source_url") or ""
        text = c.get("text") or ""
        parts.append(
            f"<details class='card' id='chunk-{_esc(cid)}'>"
            f"<summary><code>{_esc(cid)}</code> · {_esc(_truncate(url, 80))} · {len(text)} chars</summary>"
            f"<pre class='blob'>{_esc(text)}</pre></details>"
        )
    return "\n".join(parts)


def _insight_card(ins: dict, data: dict) -> str:
    iid = ins.get("insight_id") or ""
    cids = ins.get("chunk_ids") or []
    cite_btns = " ".join(
        f"<a class='cite' href='#chunk-{_esc(c)}'>{_esc(c)}</a>" for c in cids
    )
    chunk_panels = []
    for c in cids:
        ch = data["chunk_by_id"].get(c)
        if not ch:
            continue
        chunk_panels.append(
            f"<details><summary>Evidence chunk <code>{_esc(c)}</code></summary>"
            f"<pre class='blob'>{_esc(ch.get('text') or '')}</pre></details>"
        )
    return (
        f"<article class='insight' id='insight-{_esc(iid)}'>"
        f"<div class='insight-head'><code>{_esc(iid)}</code> · "
        f"{_esc(ins.get('sentiment'))} ({_esc(ins.get('sentiment_score'))}) · "
        f"{_esc(ins.get('persona'))} · conf={_esc(ins.get('confidence'))}</div>"
        f"<p>{_esc(ins.get('text'))}</p>"
        f"<blockquote>{_esc(ins.get('quote'))}</blockquote>"
        f"<div class='cite-row'>chunks: {cite_btns or '—'}</div>"
        f"{''.join(chunk_panels)}"
        f"</article>"
    )


def _render_themes_insights(data: dict) -> str:
    themes = data["themes"]
    insights = data["insights"]
    if not themes and not insights:
        return "<p class='muted'>No insights/themes.</p>"

    by_theme: dict[str, list] = {}
    for ins in insights:
        tid = ins.get("theme_id")
        if tid:
            by_theme.setdefault(tid, []).append(ins)

    # Fallback: theme.insight_indices when insights lack theme_id
    if themes and not by_theme:
        for t in themes:
            tid = t.get("theme_id") or t.get("name") or "theme"
            idxs = t.get("insight_indices") or []
            by_theme[tid] = [
                insights[i] for i in idxs if isinstance(i, int) and 0 <= i < len(insights)
            ]

    placed = {id(x) for xs in by_theme.values() for x in xs}
    unthemed = [i for i in insights if id(i) not in placed]

    parts = []
    if not themes and insights:
        parts.append("<section class='theme'><h3>All insights</h3>")
        parts.extend(_insight_card(ins, data) for ins in insights)
        parts.append("</section>")
        return "\n".join(parts)

    for t in themes:
        tid = t.get("theme_id") or t.get("name")
        name = t.get("name") or tid
        sev = t.get("severity_score")
        weak = t.get("is_weakness")
        desc = t.get("description") or ""
        members = by_theme.get(t.get("theme_id") or "", []) or by_theme.get(tid, [])

        parts.append(
            f"<section class='theme' id='theme-{_esc(tid)}'>"
            f"<h3>{_esc(name)} "
            f"<span class='pill'>sev={_esc(sev)}</span> "
            f"<span class='pill {'weak' if weak else ''}'>"
            f"{'weakness' if weak else 'strength/neutral'}</span></h3>"
            f"<p class='muted'>{_esc(_truncate(desc, 350))}</p>"
        )
        if t.get("differentiation_move"):
            parts.append(f"<p><em>Differentiation:</em> {_esc(t.get('differentiation_move'))}</p>")
        parts.extend(_insight_card(ins, data) for ins in members)
        parts.append("</section>")

    if unthemed:
        parts.append("<section class='theme'><h3>Unthemed insights</h3>")
        parts.extend(_insight_card(ins, data) for ins in unthemed)
        parts.append("</section>")
    return "\n".join(parts)


def _render_artifact(data: dict) -> str:
    art = data["artifact"]
    if not art:
        return "<p class='muted'>No artifact.json</p>"

    atype = art.get("artifact_type") or "?"
    theme = art.get("theme_name")
    parts = [
        f"<p><strong>Type:</strong> {_esc(atype)}"
        + (f" · <strong>Theme:</strong> {_esc(theme)}" if theme else "")
        + "</p>"
    ]

    # SWOT structured view
    swot = art.get("swot")
    if not swot and isinstance(art.get("report"), dict):
        swot = art["report"].get("swot")
    if swot and isinstance(swot, dict):
        parts.append("<div class='swot-grid'>")
        for key in ("strengths", "weaknesses", "opportunities", "threats"):
            items = swot.get(key) or []
            lis = "".join(f"<li>{_esc(x)}</li>" for x in items) or "<li class='muted'>(empty)</li>"
            parts.append(f"<div class='swot-box'><h4>{_esc(key.title())}</h4><ul>{lis}</ul></div>")
        parts.append("</div>")

    content = art.get("content") or ""
    # If content is JSON string of report, show pretty; else markdown-ish pre
    body = content
    if content.strip().startswith("{"):
        try:
            body = json.dumps(json.loads(content), indent=2)
        except json.JSONDecodeError:
            pass
    parts.append(f"<pre class='artifact-body'>{_linkify_ids(body)}</pre>")

    citations = art.get("citations") or []
    if isinstance(citations, str):
        try:
            citations = json.loads(citations)
        except json.JSONDecodeError:
            citations = []
    if citations:
        parts.append("<h3>Structured citations</h3>")
        for cite in citations:
            iid = cite.get("insight_id") or ""
            cids = cite.get("chunk_ids") or []
            chunk_panels = []
            for c in cids:
                ch = data["chunk_by_id"].get(c)
                if ch:
                    chunk_panels.append(
                        f"<details><summary><code>{_esc(c)}</code></summary>"
                        f"<pre class='blob'>{_esc(ch.get('text') or '')}</pre></details>"
                    )
            parts.append(
                f"<div class='cite-card' id='cite-{_esc(iid)}'>"
                f"<div><a class='cite' href='#insight-{_esc(iid)}'><code>{_esc(iid)}</code></a> · {_esc(cite.get('source'))}</div>"
                f"<p>{_esc(cite.get('claim_text'))}</p>"
                f"<blockquote>{_esc(cite.get('quote'))}</blockquote>"
                f"{''.join(chunk_panels)}"
                f"</div>"
            )
    return "\n".join(parts)


CSS = """
:root {
  --bg: #f6f4ef; --card: #fff; --ink: #1a1a1a; --muted: #666;
  --line: #ddd6c8; --accent: #0b6e4f; --warn: #7a3e00; --weak: #8b1e1e;
  --mono: ui-monospace, SFMono-Regular, Menlo, monospace;
  --sans: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif;
}
* { box-sizing: border-box; }
body { margin: 0; font-family: var(--sans); color: var(--ink); background: var(--bg); line-height: 1.45; }
a { color: var(--accent); }
.wrap { max-width: 1100px; margin: 0 auto; padding: 1.5rem 1.25rem 4rem; }
header.page { border-bottom: 1px solid var(--line); margin-bottom: 1.5rem; padding-bottom: 1rem; }
header.page h1 { margin: 0 0 .35rem; font-size: 1.75rem; }
.muted { color: var(--muted); }
.nav { display: flex; flex-wrap: wrap; gap: .5rem 1rem; margin: 1rem 0; font-size: .95rem; }
.nav a { text-decoration: none; border-bottom: 1px solid var(--line); }
section.block { background: var(--card); border: 1px solid var(--line); border-radius: 6px; padding: 1rem 1.1rem; margin: 1.25rem 0; }
section.block > h2 { margin: 0 0 .75rem; font-size: 1.15rem; }
.card { margin: .5rem 0; border: 1px solid var(--line); border-radius: 4px; padding: .4rem .6rem; background: #fafaf7; }
.blob { white-space: pre-wrap; word-break: break-word; font-family: var(--mono); font-size: .78rem; max-height: 320px; overflow: auto; background: #111; color: #e8e4d9; padding: .75rem; border-radius: 4px; }
.theme { margin: 1rem 0 1.5rem; padding-bottom: 1rem; border-bottom: 1px dashed var(--line); }
.theme h3 { margin: 0 0 .4rem; }
.insight { background: #fafaf7; border-left: 3px solid var(--accent); padding: .6rem .8rem; margin: .6rem 0; }
.insight-head { font-family: var(--mono); font-size: .75rem; color: var(--muted); margin-bottom: .35rem; }
blockquote { margin: .4rem 0; padding: .4rem .7rem; border-left: 3px solid var(--line); color: #333; font-size: .95rem; }
.pill { display: inline-block; font-size: .7rem; font-family: var(--mono); background: #e8efe9; padding: .1rem .4rem; border-radius: 3px; margin-right: .25rem; }
.pill.weak { background: #f3e0e0; color: var(--weak); }
.score-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: .5rem; margin-bottom: .75rem; }
.score-cell { border: 1px solid var(--line); border-radius: 4px; padding: .5rem; background: #fafaf7; }
.score-label { font-size: .7rem; color: var(--muted); font-family: var(--mono); }
.score-val { font-size: 1.2rem; font-weight: 600; }
.warn { background: #fff6e8; border: 1px solid #e8c48a; padding: .6rem .8rem; border-radius: 4px; color: var(--warn); }
.cite { font-family: var(--mono); font-size: .78rem; }
.cite-row { margin-top: .35rem; }
.cite-card { border: 1px solid var(--line); padding: .6rem .8rem; margin: .5rem 0; border-radius: 4px; }
.artifact-body { white-space: pre-wrap; word-break: break-word; font-family: var(--mono); font-size: .8rem; background: #fafaf7; border: 1px solid var(--line); padding: .8rem; border-radius: 4px; max-height: 640px; overflow: auto; }
.swot-grid { display: grid; grid-template-columns: 1fr 1fr; gap: .75rem; margin: .75rem 0 1rem; }
.swot-box { border: 1px solid var(--line); border-radius: 4px; padding: .6rem .8rem; background: #fafaf7; }
.swot-box h4 { margin: 0 0 .4rem; font-size: .9rem; }
.swot-box ul { margin: 0; padding-left: 1.1rem; }
table.index { width: 100%; border-collapse: collapse; font-size: .92rem; }
table.index th, table.index td { text-align: left; padding: .45rem .5rem; border-bottom: 1px solid var(--line); vertical-align: top; }
table.index th { font-size: .75rem; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
.target { outline: 2px solid var(--accent); outline-offset: 2px; }
@media (max-width: 700px) { .swot-grid { grid-template-columns: 1fr; } }
"""

JS = """
document.querySelectorAll('a.cite[href^="#"]').forEach(a => {
  a.addEventListener('click', () => {
    const id = a.getAttribute('href').slice(1);
    const el = document.getElementById(id);
    if (!el) return;
    if (el.tagName === 'DETAILS') el.open = true;
    el.classList.add('target');
    setTimeout(() => el.classList.remove('target'), 1600);
  });
});
"""


def render_run_html(data: dict) -> str:
    comp = data["competitor"]
    name = comp.get("name") or "?"
    sector = comp.get("sector") or ""
    model = data["meta"].get("model") or "?"
    captured = data["meta"].get("captured_at") or ""
    art_type = (data["artifact"] or {}).get("artifact_type") or "—"
    n_ins = len(data["insights"])
    n_thm = len(data["themes"])
    n_chk = len(data["chunks"])

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{_esc(data['run_id'])} — {_esc(name)}</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<header class="page">
  <p class="muted"><a href="index.html">← All runs</a></p>
  <h1>{_esc(data['run_id'])}: {_esc(name)}</h1>
  <p class="muted">{_esc(sector)} · model {_esc(model)} · captured {_esc(captured)} · artifact {_esc(art_type)}</p>
  <p>{n_chk} chunks · {n_ins} insights · {n_thm} themes</p>
  <nav class="nav">
    <a href="#scores">Scores</a>
    <a href="#sources">Sources</a>
    <a href="#chunks">Chunks</a>
    <a href="#insights">Themes & insights</a>
    <a href="#artifact">Artifact</a>
  </nav>
</header>

<section class="block" id="scores"><h2>Scores</h2>{_render_scores(data['scores'])}</section>
<section class="block" id="sources"><h2>Sources</h2>{_render_sources(data)}</section>
<section class="block" id="chunks"><h2>Chunks</h2>{_render_chunks(data)}</section>
<section class="block" id="insights"><h2>Themes & insights</h2>{_render_themes_insights(data)}</section>
<section class="block" id="artifact"><h2>Artifact</h2>{_render_artifact(data)}</section>

<p class="muted">Label this run in <code>evals/labels/labels.csv</code> (pass, failing_stage, note).</p>
</div>
<script>{JS}</script>
</body>
</html>
"""


def render_index(rows: list[dict]) -> str:
    trs = []
    for r in rows:
        sc = r["scores"].get("overall_score")
        sc_s = "—" if sc is None else sc
        flagged = r["scores"].get("flagged")
        err_n = len(r["errors"])
        trs.append(
            "<tr>"
            f"<td><a href='{_esc(r['run_id'])}.html'><code>{_esc(r['run_id'])}</code></a></td>"
            f"<td>{_esc(r['competitor'].get('name'))}</td>"
            f"<td>{_esc((r['artifact'] or {}).get('artifact_type') or '—')}</td>"
            f"<td>{len(r['insights'])}</td>"
            f"<td>{len(r['themes'])}</td>"
            f"<td>{_esc(sc_s)}</td>"
            f"<td>{_esc(flagged)}</td>"
            f"<td>{err_n}</td>"
            f"<td class='muted'>{_esc(_truncate(', '.join(r['meta'].get('urls') or []) or '', 60))}</td>"
            "</tr>"
        )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>RivalIQ eval review</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<header class="page">
  <h1>RivalIQ — Phase 1 review</h1>
  <p class="muted">{len(rows)} fixture runs. Open a run, check groundedness / quality, then fill <code>evals/labels/labels.csv</code>.</p>
  <p class="muted">failing_stage values: collector | clusterer | writer | evaluator | unclear</p>
</header>
<table class="index">
<thead><tr>
  <th>Run</th><th>Competitor</th><th>Artifact</th><th>Insights</th><th>Themes</th>
  <th>Overall</th><th>Flagged</th><th>Errors</th><th>URLs</th>
</tr></thead>
<tbody>
{''.join(trs)}
</tbody>
</table>
</div>
</body>
</html>
"""


def seed_labels_csv(labels_path: Path, runs: list[dict]) -> None:
    """Ensure every run_id has a row; preserve existing pass/fail/notes."""
    existing: dict[str, dict] = {}
    if labels_path.exists():
        lines = labels_path.read_text(encoding="utf-8").splitlines()
        if lines:
            header = lines[0].split(",")
            for line in lines[1:]:
                if not line.strip():
                    continue
                # simple CSV split (notes may contain commas — keep rest joined)
                parts = line.split(",", 4)
                while len(parts) < 5:
                    parts.append("")
                rid = parts[0].strip()
                existing[rid] = {
                    "run_id": rid,
                    "artifact_type": parts[1].strip(),
                    "pass": parts[2].strip(),
                    "failing_stage": parts[3].strip(),
                    "note": parts[4] if len(parts) > 4 else "",
                }

    out_lines = ["run_id,artifact_type,pass,failing_stage,note"]
    seen = set()
    for r in runs:
        rid = r["run_id"]
        seen.add(rid)
        art = (r["artifact"] or {}).get("artifact_type") or ""
        prev = existing.get(rid, {})
        out_lines.append(
            ",".join([
                rid,
                prev.get("artifact_type") or art,
                prev.get("pass") or "",
                prev.get("failing_stage") or "",
                prev.get("note") or "",
            ])
        )
    # keep any extra rows (e.g. demo) not in runs list
    for rid, prev in existing.items():
        if rid in seen:
            continue
        out_lines.append(
            ",".join([
                rid,
                prev.get("artifact_type") or "",
                prev.get("pass") or "",
                prev.get("failing_stage") or "",
                prev.get("note") or "",
            ])
        )

    labels_path.parent.mkdir(parents=True, exist_ok=True)
    labels_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


def main() -> None:
    p = argparse.ArgumentParser(description="Render Phase 1 review HTML from fixtures")
    p.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES)
    p.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    p.add_argument("--run-id", action="append", default=[], help="Only these run ids")
    p.add_argument("--labels", type=Path, default=ROOT / "evals" / "labels" / "labels.csv")
    args = p.parse_args()

    run_dirs = list_run_dirs(args.fixtures_dir)
    if args.run_id:
        want = set(args.run_id)
        run_dirs = [d for d in run_dirs if d.name in want]

    if not run_dirs:
        raise SystemExit(f"No fixture runs found under {args.fixtures_dir}")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for d in run_dirs:
        data = load_run(d)
        rows.append(data)
        out = args.out_dir / f"{data['run_id']}.html"
        out.write_text(render_run_html(data), encoding="utf-8")
        print(f"wrote {out.relative_to(ROOT)}")

    index = args.out_dir / "index.html"
    index.write_text(render_index(rows), encoding="utf-8")
    print(f"wrote {index.relative_to(ROOT)}")

    seed_labels_csv(args.labels, rows)
    print(f"updated {args.labels.relative_to(ROOT)} ({len(rows)} runs)")


if __name__ == "__main__":
    main()
