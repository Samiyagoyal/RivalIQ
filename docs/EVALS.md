# RivalIQ AI Evals — Learning Notes & Stack Choice

## Three layers (do not mix them up)

| Layer | Question | RivalIQ status |
|-------|----------|----------------|
| **Offline / CI evals** | Did this prompt or agent regress on a fixed test set? | DeepEval in `backend/tests/evals/` |
| **Online / runtime judge** | Is *this* battlecard good enough to show the user? | `EvaluatorAgent` (LLM-as-judge or White Circle) |
| **Observability** | Which tools ran, with what args, cost, and latency? | Langfuse spans on gateway + tools |

## Concepts to know

1. **Golden dataset** — fixed inputs + expected properties (not always exact string match).
2. **Deterministic checks** — JSON schema, citations present, themes non-empty ($0 cost).
3. **LLM-as-judge / G-Eval** — another model scores output against a rubric.
4. **Agent metrics** — right tools called? Task finished?
5. **Human labels** — spot-check so the judge is not blindly trusted.

## Framework comparison (why we picked what we did)

| Framework | Best at | RivalIQ fit |
|-----------|---------|-------------|
| **DeepEval** | Pytest-style tests, G-Eval rubrics, agent tool checks | **Chosen for offline evals** — Python-native, maps to our 5 rubrics |
| **Promptfoo** | YAML regression, model A/B, red-team | Later for prompt diffs; weaker for multi-step agent loops |
| **Ragas** | RAG faithfulness / context recall | Skip for now — no embeddings/RAG yet |
| **Langfuse** | Traces, tool spans, cost, online scores | **Chosen for observability** — free local Docker + free cloud tier |
| **Braintrust / LangSmith** | Hosted experiment UX | Nice but more lock-in for learning |
| **White Circle** | Hosted quality API | Optional alternate runtime judge |

## Locked stack

- **Offline:** DeepEval — G-Eval metrics aligned with `EVAL_THRESHOLDS` in `backend/config.py`
- **Online:** Keep `EvaluatorAgent` (same five rubrics)
- **Traces:** Langfuse wrapping `ModelGateway` and agent tools

## Rubrics (shared by UI, runtime judge, and DeepEval)

- `relevance` ≥ 0.6
- `evidence_coverage` ≥ 0.5
- `hallucination_risk` ≥ 0.4 (higher = safer)
- `actionability` ≥ 0.5
- `freshness` ≥ 0.4

## Credit-saving workflow

1. Run 1–2 live pipelines → export to `backend/fixtures/runs/`
2. Set `USE_FIXTURES=1` to replay without scrape/LLM
3. Run DeepEval deterministic tests ($0)
4. Optionally run G-Eval on a tiny set when you have credits
5. Host last, seeded with fixtures so demos survive without API keys
