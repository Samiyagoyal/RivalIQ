# Eval capture / replay

Writes stage outputs during a live pipeline so evals can replay **without** scrape/LLM.

## Env flags (`config.py`)

| Flag | Effect |
|------|--------|
| `RIVALIQ_CAPTURE=1` | Persist chunks/insights/themes under `evals/fixtures/<run_id>/` |
| `RIVALIQ_REPLAY=<run_id>` | Load those stages instead of calling tools/LLM |
| `RIVALIQ_RUN_ID` | Optional fixed run id when capturing |

When capture or replay is on, `USE_TOOL_AGENT` is forced off (scripted path).

## Modules

| File | Role |
|------|------|
| `session.py` | Per-request capture session |
| `store.py` | Read/write stage JSON |
| `paths.py` | Fixture directory layout |
| `ids.py` | Stable chunk / insight / theme ids |

Product demo fixtures (`USE_FIXTURES` + `backend/fixtures/`) are separate from this path.
