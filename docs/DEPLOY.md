# Deploy RivalIQ (after local evals)

Deploy **last** — after fixtures, DeepEval, and a local seed work. That way the hosted demo still shows proof runs when API credits run out.

## Recommended: Railway (free tier)

This repo already has `Dockerfile` + `railway.json`.

1. Push the repo to GitHub.
2. [railway.app](https://railway.app) → New Project → Deploy from GitHub → select this repo.
3. Set environment variables:

| Variable | Demo (no credits) | Live |
|----------|-------------------|------|
| `USE_FIXTURES` | `1` | `0` |
| `FIXTURE_RUN_ID` | `acme_saas_v1` | — |
| `ANTHROPIC_API_KEY` | optional | required |
| `USE_TOOL_AGENT` | `0` (fixtures) | `1` |
| `LANGFUSE_PUBLIC_KEY` / `SECRET` | optional | optional |

4. Optional: add a volume mounted at `/app/backend` if you want SQLite to persist across deploys. Otherwise seed on each boot:

```bash
# one-shot after deploy (Railway shell or release command)
cd backend && uv run python scripts/seed_fixtures.py
```

Or hit `POST https://<your-app>/api/runs/seed` once the service is up.

5. Public URL serves the Vite build via FastAPI (`frontend/dist`).

## Local credit-safe demo

```bash
cp .env.example .env
# set USE_FIXTURES=1  (no ANTHROPIC_API_KEY needed)

cd backend && uv sync --group dev
uv run python scripts/seed_fixtures.py
uv run uvicorn main:app --port 8001 --reload

# another terminal
cd frontend && npm install && npm run dev
```

Open http://localhost:5173 → Monitoring → **Seed fixture** / **Pipeline runs**.

## Offline evals ($0)

```bash
cd backend
uv sync --group dev
uv run pytest tests/evals/test_fixture_schema.py -q
```

Optional LLM-as-judge (uses credits):

```bash
RUN_LLM_EVALS=1 uv run pytest tests/evals/test_deepeval_rubrics.py -q
```

## Langfuse (local Docker)

```bash
# see https://langfuse.com/docs/deployment/self-host
# Then set LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_HOST in .env
```

Tool spans appear under traces named `tool_agent.run_ingest` and `tool.*`.
