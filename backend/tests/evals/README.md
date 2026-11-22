# Backend offline evals

Pytest checks against the golden product fixture (`backend/fixtures/runs/acme_saas_v1`).

```bash
cd backend
PYTHONPATH=. pytest tests/evals/test_fixture_schema.py -q   # $0, no LLM
RUN_LLM_EVALS=1 pytest tests/evals/test_deepeval_rubrics.py -q  # optional G-Eval
```

Broader harness (judges, Level-1 checks, capture scripts): see repo-root `evals/`.
