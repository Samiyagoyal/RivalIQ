# Golden fixture: `acme_saas_v1`

Synthetic competitive-intel run for **Acme Analytics** (SaaS).

Used for:
- Offline DeepEval / schema tests (`backend/tests/evals/`)
- `USE_FIXTURES=1` replay (no scrape, no LLM)
- `POST /api/runs/seed` and `scripts/seed_fixtures.py`
- Portfolio proof when API credits run out

Files: `manifest.json`, `sources.json`, `insights.json`, `themes.json`, `artifact.json`, `report.json`
