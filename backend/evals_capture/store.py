"""Read/write fixture stage files under evals/fixtures/<run_id>/."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from evals_capture.paths import STAGE_FILES, ensure_evals_tree, fixture_dir

logger = logging.getLogger(__name__)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def save_stage(run_id: str, stage: str, data: Any) -> Path:
    ensure_evals_tree()
    if stage not in STAGE_FILES:
        raise ValueError(f"Unknown stage '{stage}'. Expected one of {list(STAGE_FILES)}")
    path = fixture_dir(run_id) / STAGE_FILES[stage]
    _write_json(path, data)
    logger.info(f"[EVAL_CAPTURE] wrote {path}")
    return path


def load_stage(run_id: str, stage: str) -> Any:
    if stage not in STAGE_FILES:
        raise ValueError(f"Unknown stage '{stage}'. Expected one of {list(STAGE_FILES)}")
    path = fixture_dir(run_id) / STAGE_FILES[stage]
    if not path.is_file():
        raise FileNotFoundError(f"Replay missing stage file: {path}")
    logger.info(f"[EVAL_REPLAY] loaded {path}")
    return _read_json(path)


def stage_exists(run_id: str, stage: str) -> bool:
    return (fixture_dir(run_id) / STAGE_FILES[stage]).is_file()


def load_meta(run_id: str) -> Dict[str, Any]:
    path = fixture_dir(run_id) / STAGE_FILES["meta"]
    if not path.is_file():
        return {}
    return _read_json(path)


def update_meta(run_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    meta = load_meta(run_id)
    meta.update(patch)
    save_stage(run_id, "meta", meta)
    return meta


def list_fixture_run_ids() -> list[str]:
    ensure_evals_tree()
    root = fixture_dir("").parent
    if not root.is_dir():
        return []
    return sorted(
        p.name for p in root.iterdir()
        if p.is_dir() and (p / STAGE_FILES["meta"]).is_file()
    )
