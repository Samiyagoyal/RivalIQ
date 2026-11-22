# Scraper / collector improvement plan (review draft)

**Naming:** Use **both** on purpose.

| Term | Meaning here |
|------|----------------|
| **Scraper** | Stage 1 only: fetch → extract (Trafilatura) → gate → Firecrawl fallback → stored text |
| **Collector** | The RivalIQ stage (`CollectorAgent`, taxonomy `failing_stage=collector`): scrape **plus** PDF, research, chunking, scoped input (Stage 2), and agentic source finding (Stage 3) |

So the title is “Scraper / collector”: Stage 1 is the scraper fix; the full plan improves the collector stage end-to-end. Prefer this over “collector-only” (hides Stage 1) or “scraper-only” (drops Stages 2–3).

**Relation to earlier Cursor plan** (`scraper_collector_fixes`): that draft was Stage-1-shaped (Playwright + trafilatura + shallow gates). **This file supersedes it** for review: Firecrawl instead of Playwright as paid fallback, plus Stage 2 (focus) and Stage 3 (Gemini tools). Ignore the older plan if they conflict.

**Status:** plan only — no product code in this doc.  
**Stack note:** RivalIQ LLM path is Gemini. Judges stay frozen.  
**Taxonomy:** [evals/labels/taxonomy.md](../labels/taxonomy.md), labels in [evals/labels/labels.csv](../labels/labels.csv).  
**Collector fails called out:** `run_02`, `run_05`, `run_08`, `run_13`, `run_16`, `run_17` (plus soft misses like Reddit on `run_14`).

## Fixed (do not change in these stages)

- Judge prompts/metrics: groundedness, specificity, actionability (`evals/judges/`)
- Writer, citation format, clusterer
- Capture/replay (`RIVALIQ_CAPTURE` / `RIVALIQ_REPLAY`); **never overwrite** `evals/fixtures/` v1 — write live re-runs to `evals/fixtures_v2/`

## Why three stages

| Stage | Question it answers |
|-------|---------------------|
| 1 | If the user already gave URLs, can we extract usable text and refuse junk? (**same URLs** — no new page selection) |
| 2 | Does a required focus stop generic “Salesforce”-style analysis? |
| 3 | Can an agent find enough good sources (pricing / product / news) and stop? (**may fetch different pages**) |

Measure each stage only against the previous stage’s results so effects stay separable. Do not mix “fetch better from the same URL” with “follow/discover different URLs” inside Stage 1.

---

## Current collector (investigation targets)

| Piece | Where |
|-------|--------|
| API ingest | `backend/routes/sources.py` → `Orchestrator.ingest_sources` |
| Collector stage | `Orchestrator._collector_stage` |
| Fetch / HTML / research | `backend/agents/collector.py` — `fetch_url`, `_extract_*`, `research_competitor` |
| PDF | `CollectorAgent.extract_pdf` (pypdf) |
| Chunk IDs | `build_structured_chunks` + `evals_capture/ids.py` |
| Quality gate (already partial) | `backend/agents/content_gate.py` — min chunk chars, printable ratio, severely thin (&lt;400 usable chars) → skip confident artifact |

**What “drop short / refuse severely thin” means today:** discard chunks &lt;~40 chars or low printable ratio; if remaining usable text &lt;400 chars, flag the run and do not emit a confident artifact. That still lets through **shallow chrome** (archive/hub/PDP with hundreds of printable but useless chars) — Stage 1 must fix extraction + shallow refuse, not only the 400-char floor.

---

## Stage 1 — Deterministic scraper fix (no tool calling)

### Goal

Same user URLs → better text in storage, honest fail when still thin. No agent loop. No hub link-following (that changes which pages are used → Stage 3 / optional flagged experiment).

### Diagnose failing runs (per source)

Before coding, classify each source in the six runs (and siblings) into: `403` / `timeout` / `js_spa` / `paywall` / `boilerplate_hub` / `tiny` / `bad_pdf` / `ok_but_overbroad_cites` (run_02 is mostly citation breadth on rich McDonald’s copy — **not** a scrape rewrite; Stage 1 only ensures metrics don’t mis-blame collector).

Expected pattern from fixtures: hubs/archives/PDPs/SPA shells with printable chrome, not recorded 403s. For hub URLs, Stage 1 success = better extract and/or honest `shallow`/`insufficient` on **that** page — not silently swapping in article children.

### Essential chain (simplest that works)

```
URL → httpx fetch
    → Trafilatura main-text (fallback: current BS4)
    → quality gate (usable chars, printable ratio, shallow heuristics)
    → if thin/failed AND FIRECRAWL_API_KEY set → Firecrawl scrape
    → gate again
    → usable chunks | flagged source
```

Run-level: if **no usable sources** remain → return **`insufficient source content`** (no confident artifact). Reuse/extend existing `assess_content` + orchestrator skip path.

**Reddit (essential, tiny):** rewrite `reddit.com` → `old.reddit.com` before fetch.

**Hub follow — not Stage 1 essential.** Following links from a hub changes which pages get used (= source selection). That muddies Stage 1 vs Stage 3. Options if tried at all:

- **Nice-to-have / separate experiment:** behind `HUB_FOLLOW=1`, reported as its **own line** in `stage1_vs_baseline` (with vs without hub follow), never folded into the main Stage 1 headline; or
- Defer entirely to Stage 3 (agent chooses article URLs).

Default: **defer**; Adidas/LV-class hubs may land as `shallow` / insufficient until Stage 3 finds real articles.

### PDF recommendation

| Approach | Pros | Cons |
|----------|------|------|
| Current pypdf | Free, local, already wired; true document extract | Weak on tables/charts / scanned decks |
| Firecrawl PDF | One vendor with HTML fallback | Cost; quality varies |
| Gemini native PDF | Strong on tables/charts/slides | Transcription is **model output**, not the PDF bytes |

**Recommend:** keep **pypdf as default**; if extracted text &lt; gate threshold and file looks like a deck (few chars / many pages), optional **Gemini PDF extract** with safeguards:

1. Always set `scrape_method=gemini_pdf` on those sources (visible in fixtures/metrics).
2. Prompt for **verbatim transcription only** (no paraphrase / summary).
3. **Hard gate before relying on it:** spot-check **2–3** labeled PDFs (e.g. `run_13`-style) against the real file. Quotes that “pass” citation checks must appear in the PDF (or a human-verified transcript). If Gemini paraphrases/hallucinates, **do not** ship Gemini PDF as the default fallback — keep pypdf + flag thin, or try Firecrawl PDF instead.

Citation risk: groundedness/quote checks verify against **stored text**. If stored text is a Gemini paraphrase, quotes can “pass” while diverging from the document. Treat `gemini_pdf` sources as lower trust until the hard gate passes.

### Store per source (additive on `chunks.json` sources)

`scrape_method` (`static_trafilatura` | `bs4` | `firecrawl` | `gemini_pdf` | `pypdf`), `quality_status` (`usable` | `thin` | `shallow` | `failed`), `usable_chars`, `printable_ratio`, `http_status` / `error_class`, `publish_date` if found, optional shallow fields (`dup_paragraph_ratio`, `unique_sentence_count`, `url_class`).

### Collector metrics for baseline / compare

Also track: `sources_attempted` vs `usable`, `extract_mode` mix, `artifact_emitted_despite_thin` (should → 0), empty/failed by class. (`hub_followed` only if hub-follow experiment is on — separate line item.)

### Noise floor (before claiming Stage 1 wins)

With ~18 runs, ordinary LLM variance can move judge pass rates by several points with **no** code change; live pages may also have drifted since v1 capture.

**Before Stage 1 product changes:** re-run **3–5** v1 inputs with **current** code, live → e.g. `evals/results/noise_floor.json` (judge deltas + note page drift).  

**Rule:** Stage 1 headline improvements must be **larger than this noise band**. Cheap; makes `stage1_vs_baseline` credible.

### Files / effort / risks

| | |
|--|--|
| **Files** | `collector.py`, `content_gate.py`, `config.py`, `_collector_stage` in `orchestrator.py`; optional thin Firecrawl client module; `evals/tests/checks.py` align; deps: `trafilatura`, Firecrawl SDK |
| **Effort** | **M** |
| **Risks** | Firecrawl cost/latency; Trafilatura misses some sites; shallow heuristics false positives; Gemini PDF paraphrase risk (see hard gate) |
| **Depends on** | Noise floor + `baseline_v1.json` locked first |
| **Downstream** | Stage 2/3 both call this chain via `scrape_url` |

**Essential:** Trafilatura + gate + Firecrawl fallback + run-level insufficient content + source metrics + old.reddit + noise floor + baseline lock.  
**Nice-to-have:** publish_date parsing; richer shallow scoring; hub follow behind flag (separate compare line); Gemini PDF after hard gate passes.

### Measurement

1. **Noise floor:** 3–5 live re-runs of v1 inputs on current code → `evals/results/noise_floor.json`.
2. **Lock:** `evals/results/baseline_v1.json` — frozen judges on v1 fixtures + Level-1 pass/xfail + collector metrics. Commit before product scrape changes.
3. Implement Stage 1 (no hub follow in default path).
4. Live ingest **same 18 inputs** (same URLs) → `evals/fixtures_v2/`.
5. Write `evals/results/stage1_vs_baseline.json` (+ short `.md`): judge pass rates + collector metrics; flag whether deltas exceed noise floor.
6. Replay: `RIVALIQ_REPLAY` still loads v1 and v2; missing new keys = OK.

---

## Stage 2 — Scoped input

### Goal

Stop generic company-only runs. Focus drives selection and relevance, not citation/writer format.

### Essential fields

| Field | Required | Role |
|-------|----------|------|
| `company` | yes | Competitor name |
| `focus_area` | yes | Product line / dept / use case (e.g. “incident management”) |
| `our_angle` | no | Our product / positioning |
| `key_questions` | no | Optional list |

API/UI: extend ingest request + Competitors/Sources forms. Persist on run `input.json` for capture.

### Where focus flows (no writer format change)

1. **Source selection/filter** — Prefer URLs whose text matches focus keywords; demote unrelated pages when multiple sources exist. (Stage 3 agent uses focus in search queries.)
2. **Chunk relevance** — Soft filter or rank chunks by focus overlap before clustering (cap noise; don’t delete all if weak match).
3. **Writer prompt context only** — Prepend “Focus: …” / angle / questions to existing writer system/user context; **do not** change artifact schema or citation JSON shape.

### Golden set

- Prefer **annotate the existing 18** with a plausible `focus_area` in a sidecar `evals/labels/input_focus.csv` (or field on `input.json` copies under `fixtures_v2`) so Stage 1 URLs stay comparable.
- Plus a **small scoped set (5–8)** where focus is the point, e.g. `Salesforce — incident management`, with URLs chosen for that focus. Store under `evals/fixtures_scoped/`.

### Scoped-set comparison (required)

New scoped cases have **no** Stage 1 results yet. For those URLs:

1. Run **Stage 1 only** (no focus) → e.g. `evals/fixtures_scoped/<id>_stage1/`
2. Run **Stage 2** (same URLs + focus) → `evals/fixtures_scoped/<id>_stage2/`
3. Diff those pairs in `stage2_vs_stage1` so focus effect is not confounded with “new cases.”

Annotated-18 compare: Stage 2 (with focus) vs Stage 1 fixtures_v2 on the **same URLs**.

### Relevance metric caveat

Focus **keyword hit rate** is a weak proxy (synonyms missed). Keep it as a rough collector signal only; **rely on human spot-check** that themes address the focus. Judges stay frozen — don’t invent a new judge for this.

### Files / effort / risks

| | |
|--|--|
| **Files** | `schemas.py`, `routes/sources.py`, frontend Sources/Competitors ingest UI, `orchestrator` ingest signature, capture `input.json`, light chunk filter helper |
| **Effort** | **S–M** |
| **Risks** | Over-filtering drops good evidence; UI friction; keyword proxy over-interpreted |
| **Depends on** | Stage 1 gates so focus isn’t applied to chrome-only text |
| **Downstream** | Stage 3 agent prompt = company + focus |

**Essential:** required company + focus; pass focus into capture input + writer context string; soft chunk rank; scoped set Stage1-then-Stage2 protocol.  
**Nice-to-have:** our_angle / key_questions; fancy UI; hard source-type requirements (leave to Stage 3).

### Measurement

- Annotated 18: Stage 2 vs Stage 1 (`fixtures_v2`) → part of `evals/results/stage2_vs_stage1.json`.
- Scoped 5–8: Stage 1 (no focus) then Stage 2 (focus), same URLs → same results file, separate section.
- Frozen judges; keyword hit rate optional; **human spot-check** is the focus-quality signal.
- Compare to Stage 1 aggregates only (not raw v1 baseline) so Stage 2 effect is isolated.

---

## Stage 3 — Agentic collector experiment (Gemini function calling)

### Goal

Given company + focus, find sources covering **pricing**, **product/features**, and **recent news**, then stop — under hard budgets. Raw text must live in **our** storage (not Gemini URL-context as the scraper). This is where **different pages** (including hub → article) are allowed.

### Tools (thin wrappers)

| Tool | Behavior |
|------|----------|
| `search_web(query)` | Discover URLs |
| `scrape_url(url)` | **Stage 1 chain only**; returns text snippet + `quality_status` + source id |
| `extract_pdf(url)` | Stage 1 PDF path |
| `submit_sources(source_ids, reason)` | Agent declares done |

### Search recommendation

| Option | Pros | Cons |
|--------|------|------|
| **Gemini Google Search grounding** | Same vendor as app LLM; less glue | Grounding UX/API coupling; less control over raw SERP; may return redirects |
| **Firecrawl search** | Explicit URL list; pairs with Stage 1 scrape | Another bill; search quality TBD |

**Recommend default:** **Gemini Google Search grounding** for discovery, then **always** `scrape_url` via Stage 1. Keep **Firecrawl search as fallback** if grounding URL quality is poor.

**Experiment checks (do in Stage 3, don’t assume):**

- Are returned links **original page URLs** or **redirect/wrapper** links? Resolve to final URL before `scrape_url` if needed.
- Review **Google display / attribution requirements** for grounded results and comply if shipping grounding in product UI.

### Agent behavior

- Input: company + focus (+ optional angle/questions).
- Must aim for ≥1 usable source in each bucket: pricing, product/features, recent news (record coverage flags even if partial).
- **Stop:** `submit_sources` **or** hard limits — whichever first.

**Hard limits (code, not prompt-only):** e.g. max tool calls **12**, max usable sources **8**, max Firecrawl/Gemini scrape cost budget (env). No silent infinite loops.

### Capture / replay / tracing

- Log every tool name, args, result summary, latency, cost estimate into capture (e.g. `agent_trace.json` next to stage files).
- Replay: if trace present, skip live tools and feed recorded results (or replay from submitted source texts already in `chunks.json`).
- **Essential for Stage 3:** Langfuse (or equivalent) spans on tool calls — recommend enabling here, not Stage 1.

### Files / effort / risks

| | |
|--|--|
| **Files** | New agent module (Gemini function calling), wire optional path from ingest when `COLLECTOR_AGENT=1`, tool wrappers over Stage 1, capture trace writer, Langfuse hooks |
| **Effort** | **L** |
| **Risks** | Cost; flaky search; redirect URLs; agent invents bad URLs; replay complexity; duplicates |
| **Depends on** | Stage 1 scrape chain + Stage 2 focus fields |
| **Downstream** | None required — experiment |

**Essential:** four tools, hard limits, submit_sources, capture traces, coverage flags, Langfuse, redirect resolution check.  
**Nice-to-have:** dedupe by canonical URL; multi-query planning UI; Firecrawl search A/B; optional hub-follow as an explicit tool (not silent Stage 1 behavior).

### Measurement

- Same frozen judges on agent runs vs Stage 2 focused set → `evals/results/stage3_vs_stage2.json`.
- **Collector-only metrics:** focus relevance of sources; coverage of required types (pricing / product / news); % usable sources; freshness (publish_date or fetch age); tool calls/run; duplicate scrapes; estimated cost.
- **Success rule:** higher usable sources and coverage **without a judge regression**, **within budget**. Otherwise **shelve** the agent and keep Stage 1+2 as the production path. Shelving is a valid, good outcome.

---

## Cross-stage results layout

```
evals/results/
  noise_floor.json              # 3–5 live re-runs, current code, before Stage 1
  baseline_v1.json              # judges + Level-1 + collector metrics (commit before Stage 1 code)
  stage1_vs_baseline.json|.md   # headline must beat noise_floor
  stage2_vs_stage1.json|.md     # includes scoped Stage1→Stage2 pairs
  stage3_vs_stage2.json|.md
evals/fixtures/                 # v1 immutable
evals/fixtures_v2/              # Stage 1 live re-captures (same 18 URLs)
evals/fixtures_scoped/          # scoped set: *_stage1 and *_stage2
```

**Before/after recipe (each stage):** freeze prior JSON → change only that stage’s code → capture new fixtures dir → run frozen judges + collector scripts → write `stageN_vs_stageN-1.*`.

---

## Suggested order of work

1. Noise floor (3–5 live v1 inputs, current code) + commit `baseline_v1.json`.
2. Stage 1 essential scraper (no hub follow) + fixtures_v2 compare; claim wins only above noise.
3. Stage 2 focus fields; scoped set via Stage1-then-Stage2 on same URLs; human spot-check focus.
4. Stage 3 agent behind a flag + Langfuse; shelve if success rule fails.

## Out of scope (all stages)

Judge edits; writer/citation/clusterer rewrites; overwriting v1 fixtures; Gemini URL context as primary scrape store; folding hub follow into the Stage 1 headline metric.
