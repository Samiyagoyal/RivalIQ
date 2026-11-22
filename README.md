# RivalIQ — Competitive Research Copilot

Full-stack competitive intelligence: ingest public competitor signals → extract insights → cluster themes → draft battlecards/reports → score quality. Built to demo safely without burning API credits (fixtures + run history) and to learn real agent/eval patterns (tool calling, DeepEval, Langfuse).

## Latest design

```
                    React (Vite + Tailwind)  :5173
                              │  /api/*
                              ▼
                    FastAPI + SQLite  :8000/8001
                              │
              ┌───────────────┼───────────────┐
              ▼               ▼               ▼
         USE_FIXTURES    Tool agent      Scripted path
         (golden JSON)   (Claude tools)  (Collect→Cluster)
              │               │               │
              └───────────────┼───────────────┘
                              ▼
         content_gate → citation_validator → Evaluator
                              │
              ┌───────────────┼───────────────┐
              ▼               ▼               ▼
         PipelineRun     Langfuse        Offline evals
         (DB history)    (tool spans)    (evals/ + pytest)
```

### Data flow

1. **Sources** — paste URLs / text / PDF, or research heuristics (no third-party CI APIs).
2. **Content gate** — drop thin/non-printable scrapes; cap volume on weak inputs.
3. **Insights + themes** — LLM extract/cluster (or fixture replay).
4. **Citation validator** — drop quotes not found in source chunks.
5. **Actions** — battlecard / messaging / roadmap artifacts with citations.
6. **Runtime judge** — five rubrics; flag below thresholds.
7. **PipelineRun** — every ingest/action recorded for proof when credits run out.

### Stack

| Concern | Choice |
|---------|--------|
| UI | React + Vite + Tailwind |
| API / DB | FastAPI + SQLite (in-process orchestrator — not an external agent host) |
| LLM | Anthropic Claude and/or Gemini (`LLM_PROVIDER`) |
| Agent loop | Claude native tool use (`USE_TOOL_AGENT=1`) |
| Runtime quality | Built-in LLM-as-judge (same 5 rubrics as offline evals) |
| Offline evals | `evals/` harness + `backend/tests/evals/` (DeepEval optional) |
| Observability | Langfuse (optional) |
| Credit-safe demos | `USE_FIXTURES=1` + `acme_saas_v1` + Monitoring seed |

Layer READMEs: [`backend/agents/`](backend/agents/README.md) · [`backend/fixtures/`](backend/fixtures/README.md) · [`backend/services/`](backend/services/README.md) · [`backend/evals_capture/`](backend/evals_capture/README.md) · [`evals/`](evals/README.md)

More detail: [docs/EVALS.md](docs/EVALS.md) · [docs/DEPLOY.md](docs/DEPLOY.md)

## Features

- Competitors, sources (URL / text / PDF / research), themes, actions, reports
- Content gates + citation grounding before confident artifacts
- Tool-calling agent or scripted pipeline (Gemini forces scripted path)
- Fixture replay and Monitoring **Seed fixture** (no scrape/LLM)
- Pipeline run history (`GET /api/runs`) as portfolio proof
- Quality gauges + 5-rubric flags; offline Level-1 checks and judges under `evals/`

## Modes

| Mode | How | Behavior |
|------|-----|----------|
| **Fixture** | `USE_FIXTURES=1` | Replay `backend/fixtures/runs/acme_saas_v1/`; auto-seed on empty DB |
| **Live + tool agent** | API key + `USE_TOOL_AGENT=1` | Claude tools: fetch → extract → cluster → finish |
| **Live + scripted** | API key + tool agent off / Gemini | Fixed Collect → Cluster orchestrator path |
| **Eval capture** | `RIVALIQ_CAPTURE=1` | Write stages to `evals/fixtures/<run_id>/` |
| **Eval replay** | `RIVALIQ_REPLAY=<id>` | Zero scrape/LLM from captured stages |

## Quick start

### Prerequisites

- Python 3.11+ ([uv](https://docs.astral.sh/uv/) recommended) and Node 18+
- Optional: `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` for live AI

### Credit-safe demo (recommended first)

```bash
cp .env.example .env
# set USE_FIXTURES=1

cd backend && uv sync --group dev   # or: python3 -m venv .venv && pip install ...
uv run python scripts/seed_fixtures.py
uv run uvicorn main:app --host 0.0.0.0 --port 8001 --reload

# other terminal
cd frontend && npm install && npm run dev
```

Open http://localhost:5173 → **Monitoring** → Seed fixture / Pipeline runs.

Or: `./start.sh`

### Live AI

In `.env`: `USE_FIXTURES=0`, set `ANTHROPIC_API_KEY` (and optionally Langfuse keys). Keep `USE_TOOL_AGENT=1` for the agent loop.

## Demo flow

1. **Competitors** — add a company (or seed fixture)
2. **Sources** — ingest URLs/text/PDF or research
3. **Themes** — severity, weaknesses, evidence
4. **Actions** — battlecard / messaging / roadmap → accept or flag
5. **Reports** — SWOT snapshot
6. **Monitoring** — quality gauges + **pipeline run history** + seed

## API (high level)

| Area | Endpoints |
|------|-----------|
| Health | `GET /api/health`, `GET /api/config` |
| CRUD | `/api/competitors`, `/sources`, `/themes`, `/actions`, `/reports` |
| Pipeline | `POST /api/sources/ingest`, research, PDF upload |
| Runs | `GET /api/runs`, `POST /api/runs/seed`, fixture list/export |
| Quality | `GET /api/monitoring` |

Swagger: http://localhost:8001/docs

## Project structure

```
rivaliq/
├── backend/
│   ├── main.py, config.py, models.py, schemas.py, database.py
│   ├── agents/           # collector, clusterer, writer, evaluator, gates, tool_agent, orchestrator
│   ├── fixtures/         # golden acme_saas_v1 + loader (exported run_* usually local-only)
│   ├── evals_capture/    # RIVALIQ_CAPTURE / REPLAY stage I/O
│   ├── integrations/     # model_gateway (Claude/Gemini), tracing (Langfuse)
│   ├── services/         # PipelineRun helpers
│   ├── routes/           # competitors, sources, themes, actions, reports, monitoring, runs
│   ├── scripts/          # seed_fixtures.py
│   └── tests/evals/      # offline schema / optional DeepEval
├── evals/                # standalone harness (Level-1 tests, judges, scripts)
├── frontend/src/pages/   # Dashboard → Monitoring
├── docs/                 # EVALS.md, DEPLOY.md
├── Dockerfile            # defaults USE_FIXTURES=1 for free hosting
└── docker-compose.langfuse.yml
```

## Evaluation rubrics

Shared by UI, runtime judge, and offline tests (`EVAL_THRESHOLDS` in `backend/config.py`):

| Metric | Flag below |
|--------|------------|
| Relevance | 0.60 |
| Evidence coverage | 0.50 |
| Hallucination risk (higher = safer) | 0.40 |
| Actionability | 0.50 |
| Freshness | 0.40 |

```bash
# $0 schema checks
cd backend && PYTHONPATH=. pytest tests/evals/test_fixture_schema.py -q

# optional LLM judge (uses credits)
RUN_LLM_EVALS=1 pytest tests/evals/test_deepeval_rubrics.py -q
```

## Deploy

Fixture-first Railway/Docker path: [docs/DEPLOY.md](docs/DEPLOY.md).

## Layered PRs

Recent work landed as stacked PRs (merge 1→6):

1. Content gates + Gemini/Anthropic provider  
2. Golden fixtures + offline schema evals  
3. PipelineRun history + seed/export API  
4. Tool-calling agent + Langfuse + orchestrator  
5. Evals harness tests and judges  
6. Pipeline runs UI + docs/deploy  
