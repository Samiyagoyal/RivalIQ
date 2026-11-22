"""
Stage-boundary capture/replay session.

All scrape/LLM stages should go through EvalSession.run_stage so replay
is centralized here, not scattered through Collector/Clusterer/Writer.
"""
from __future__ import annotations

import logging
import os
import subprocess
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, Optional

from config import CLAUDE_MODEL, GEMINI_MODEL, USE_GEMINI
from evals_capture.ids import new_run_id
from evals_capture.paths import ensure_evals_tree
from evals_capture import store


def _active_model_name() -> str:
    try:
        from integrations.model_gateway import get_model_gateway
        return get_model_gateway().active_model
    except Exception:
        return GEMINI_MODEL if USE_GEMINI else CLAUDE_MODEL

logger = logging.getLogger(__name__)

StageFn = Callable[[], Awaitable[Any]]


def _env_truthy(name: str) -> bool:
    return os.getenv(name, "").lower() in ("1", "true", "yes")


def _git_sha() -> Optional[str]:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            cwd=os.path.dirname(__file__),
        )
        return out.decode().strip()
    except Exception:
        return None


class EvalSession:
    """One pipeline run's capture or replay context."""

    def __init__(
        self,
        *,
        capture: bool = False,
        replay_id: Optional[str] = None,
        run_id: Optional[str] = None,
    ):
        self.capture = capture and not bool(replay_id)
        self.replay_id = replay_id or None
        self.run_id = replay_id or run_id or new_run_id()
        self._started = False

    @property
    def active(self) -> bool:
        return self.capture or bool(self.replay_id)

    @property
    def is_replay(self) -> bool:
        return bool(self.replay_id)

    def begin(
        self,
        *,
        competitor: Optional[Dict[str, Any]] = None,
        extra_meta: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Initialize fixture folder + meta.json (capture) or validate (replay)."""
        ensure_evals_tree()
        self._started = True
        if self.is_replay:
            if not store.stage_exists(self.run_id, "meta"):
                raise FileNotFoundError(
                    f"RIVALIQ_REPLAY={self.run_id} but evals/fixtures/{self.run_id}/meta.json missing"
                )
            logger.info(f"[EVAL] replaying run_id={self.run_id}")
            return self.run_id

        if self.capture:
            meta = {
                "run_id": self.run_id,
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "git_sha": _git_sha(),
                "model": _active_model_name(),
                "prompt_hashes": {},
                "competitor": competitor or {},
                **(extra_meta or {}),
            }
            store.save_stage(self.run_id, "meta", meta)
            if competitor is not None:
                store.save_stage(
                    self.run_id,
                    "input",
                    {
                        "competitor": competitor,
                        **(extra_meta or {}),
                    },
                )
            logger.info(f"[EVAL] capturing run_id={self.run_id}")
        return self.run_id

    async def run_stage(self, stage: str, compute: StageFn) -> Any:
        """
        Replay from disk if RIVALIQ_REPLAY is set; otherwise run compute().
        When capturing, persist the result under evals/fixtures/<run_id>/.
        """
        if not self._started and self.active:
            self.begin()

        if self.is_replay:
            return store.load_stage(self.run_id, stage)

        result = await compute()

        if self.capture:
            store.save_stage(self.run_id, stage, result)
        return result

    def save_input(self, data: Dict[str, Any]) -> None:
        if self.capture:
            store.save_stage(self.run_id, "input", data)
            store.update_meta(self.run_id, {"competitor": data.get("competitor")})

    def record_prompt_hash(self, name: str, digest: str) -> None:
        if not self.capture:
            return
        meta = store.load_meta(self.run_id)
        hashes = meta.get("prompt_hashes") or {}
        hashes[name] = digest
        store.update_meta(self.run_id, {"prompt_hashes": hashes})


_session: Optional[EvalSession] = None


def get_eval_session(*, reset: bool = False) -> EvalSession:
    """
    Singleton driven by env:
      RIVALIQ_CAPTURE=1
      RIVALIQ_REPLAY=<run_id>
      RIVALIQ_RUN_ID=<optional id when capturing>
    """
    global _session
    if reset or _session is None:
        replay = os.getenv("RIVALIQ_REPLAY", "").strip() or None
        capture = _env_truthy("RIVALIQ_CAPTURE")
        run_id = os.getenv("RIVALIQ_RUN_ID", "").strip() or None
        _session = EvalSession(capture=capture, replay_id=replay, run_id=run_id)
    return _session


def reset_eval_session() -> None:
    global _session
    _session = None
