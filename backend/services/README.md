# Services

Shared backend helpers used by routes and the orchestrator.

## `pipeline_runs.py`

First-class **PipelineRun** lifecycle:

- `start_run` / `finish_run` — status, counts, tool-call log, timestamps
- `export_competitor_snapshot` — write a fixture-style JSON bundle under `backend/fixtures/runs/`

API surface: `GET/POST /api/runs` (see `backend/routes/runs.py`).

Use this to keep a history of ingest/research/action runs for demos when API credits run out.
