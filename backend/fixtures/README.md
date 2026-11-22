# Fixtures

Golden JSON bundles for **credit-safe demos** and offline tests.

## Layout

```
fixtures/
  loader.py          # list / load / export bundles
  runs/
    acme_saas_v1/    # committed golden run (sources → insights → themes → artifact)
    run_*/           # local exports from live pipelines (usually gitignored / uncommitted)
```

## Usage

```bash
# Seed DB without API calls
uv run python scripts/seed_fixtures.py
# or POST /api/runs/seed

# Product replay
USE_FIXTURES=1 FIXTURE_RUN_ID=acme_saas_v1
```

## Bundle files

| File | Contents |
|------|----------|
| `manifest.json` | Competitor meta + run id |
| `sources.json` | Scraped / pasted text |
| `insights.json` | Extracted insights |
| `themes.json` | Clusters + weakness flags |
| `artifact.json` | Sample battlecard + evaluation |
| `report.json` | SWOT snapshot |

Distinct from `evals/fixtures/` (eval capture under `RIVALIQ_CAPTURE`).
