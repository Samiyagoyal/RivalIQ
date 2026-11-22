"""
Phase 0 eval capture / replay — stage-boundary I/O for RivalIQ pipelines.

Env:
  RIVALIQ_CAPTURE=1          write stage outputs under evals/fixtures/<run_id>/
  RIVALIQ_REPLAY=<run_id>    skip scrape/LLM; load stage outputs from that fixture
  RIVALIQ_RUN_ID=<id>        optional fixed run id when capturing (else auto)
"""
from evals_capture.session import EvalSession, get_eval_session
from evals_capture.ids import assign_chunk_ids, assign_insight_theme_ids

__all__ = [
    "EvalSession",
    "get_eval_session",
    "assign_chunk_ids",
    "assign_insight_theme_ids",
]