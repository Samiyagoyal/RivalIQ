# RivalIQ Eval System

Offline-first evaluation of the Collector → Clusterer → Writer → Evaluator pipeline.

## Phase 0 — Capture + replay (implemented)

| Env | Effect |
|-----|--------|
| `RIVALIQ_CAPTURE=1` | Write each stage to `evals/fixtures/<run_id>/` |
| `RIVALIQ_REPLAY=<run_id>` | Skip scrape/LLM; load stages from that fixture |
| `RIVALIQ_RUN_ID=<id>` | Optional fixed id when capturing |

Stage files per run:

```
evals/fixtures/<run_id>/
  input.json      # competitor + sources request
  chunks.json     # Collector output (structured chunks + sources)
  insights.json   # Clusterer output (insights + themes with stable IDs)
  artifact.json   # Writer output (content + structured citations)
  scores.json     # runtime Evaluator rubrics
  meta.json       # timestamp, git sha, model, prompt hashes
```

**Distinct from** `USE_FIXTURES` / `backend/fixtures/` (product demo seed).

### Capture one live run

```bash
cd backend
export ANTHROPIC_API_KEY=...
export RIVALIQ_CAPTURE=1
export RIVALIQ_RUN_ID=my_first_run   # optional
PYTHONPATH=. python ../evals/scripts/capture_runs.py \
  --competitor "Acme Analytics" \
  --sector "SaaS" \
  --text-file ../evals/fixtures/demo_acme_v1/input_raw.txt \
  --action-type battlecard
```

### Replay with zero API calls

```bash
cd backend
unset ANTHROPIC_API_KEY   # optional proof
export RIVALIQ_REPLAY=demo_acme_v1
PYTHONPATH=. python ../evals/scripts/replay_run.py --run-id demo_acme_v1
```

Or via the API/orchestrator with the same env vars.

### Sample fixture

`evals/fixtures/demo_acme_v1/` is a hand-built Phase 0 fixture (stable IDs + structured citations) you can replay immediately without a live capture.

## Phase 1 — Error analysis (in progress)

**Goal:** read real runs and write a failure taxonomy before coding metrics.

### Generate review HTML

```bash
python evals/scripts/render_review.py
# open evals/review/index.html
```

Each `evals/review/<run_id>.html` shows sources, chunks, themes/insights (with expandable cited chunks), the artifact (citations link to insights/chunks), and runtime scores.

### Label runs

Fill `evals/labels/labels.csv` (rows are seeded by the renderer):

| Column | Values |
|--------|--------|
| `pass` | `1` or `0` |
| `failing_stage` | `collector` \| `clusterer` \| `writer` \| `evaluator` \| `unclear` |
| `note` | one plain-language sentence |

Then group notes into `evals/labels/taxonomy.md` (failure mode → count → example run_ids → can code catch it?).

**Done when:** taxonomy exists with counts. That prioritizes Phase 2–3.

## Phase 2 — Level-1 assertions (implemented)

Deterministic ($0) checks over every `evals/fixtures/<run_id>/`. Shared logic lives in `evals/tests/checks.py` (reusable later at runtime).

```bash
# from repo root
PYTHONPATH=. pytest evals/tests -q
# or
cd evals && pytest -q
```

| Suite | What |
|-------|------|
| `test_level1_structural.py` | IDs resolve, artifact present, citation IDs, score ranges (SWOT may have null scores) |
| `test_level1_taxonomy_gates.py` | Thin-content→no fat artifact; over-broad chunk cites; thin theme/insight caps; quote∈chunk. Known-bad fixtures `xfail` until product gates land. |

Taxonomy-driven priorities: no-content gate, citation specificity, thin-input caps. Evaluator calibration waits for Phase 3.

## Phase 3 — Binary LLM judges (implemented)

For taxonomy modes code can’t catch well: **groundedness**, **specificity**, **actionability**.

Prompts: `evals/judges/*.md`  
Runner: `evals/judges/runner.py` (ModelGateway + disk cache)  
CLI:

```bash
cd backend
PYTHONPATH=. python ../evals/scripts/run_judges.py --run-id run_03
PYTHONPATH=. python ../evals/scripts/run_judges.py \
  --run-id run_03 --run-id run_13 --judges groundedness,specificity,actionability

# Align judge vs human (export → you label → score)
PYTHONPATH=. python ../evals/scripts/align_judge.py export \
  --run-id run_03 --judge groundedness --out ../evals/labels/align_groundedness.csv
# fill human_verdict, then:
PYTHONPATH=. python ../evals/scripts/align_judge.py score \
  --csv ../evals/labels/align_groundedness.csv
```

Optional live pytest:

```bash
RUN_LLM_JUDGES=1 PYTHONPATH=backend:evals/tests pytest evals/tests/test_phase3_judges.py -q
```

Metrics append to `evals/results/results.jsonl`; cache under `evals/results/judge_cache/`.

**Done when:** groundedness FAIL precision/recall ≥ ~0.8 vs your labels (tune prompts via `align_judge.py`).

## Later phases

4. Golden recall
5. Pairwise
6. Tracking / close the loop
