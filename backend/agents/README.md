# Agents

Pipeline agents for RivalIQ competitive research.

| Module | Role |
|--------|------|
| `collector.py` | Fetch URLs / PDFs / research; chunk text; apply content gate |
| `clusterer.py` | LLM extract insights + cluster themes |
| `writer.py` | Battlecards, messaging, roadmap, snapshot reports |
| `evaluator.py` | Runtime 5-rubric quality scores (LLM-as-judge / White Circle) |
| `content_gate.py` | Drop thin/unusable scrapes; cap theme volume on thin input |
| `citation_validator.py` | Drop evidence/quotes not grounded in source chunks |
| `tool_agent.py` | Claude native tool-use loop (fetch → extract → cluster → finish) |
| `orchestrator.py` | Coordinates ingest / research / actions / reports + fixture/agent modes |

## Modes (see `config.py`)

- **Live scripted** — fixed Collect → Cluster path
- **Tool agent** — `USE_TOOL_AGENT=1` (disabled for Gemini / capture-replay)
- **Fixtures** — `USE_FIXTURES=1` replays `backend/fixtures/` (no scrape/LLM)

## Related

- Observability: `backend/integrations/tracing.py` (Langfuse)
- Capture/replay for evals: `backend/evals_capture/`
- Offline evals: `evals/` and `backend/tests/evals/`
