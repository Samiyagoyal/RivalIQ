"""Paths for the repo-root evals/ tree."""
from __future__ import annotations

from pathlib import Path

# backend/evals_capture/ → backend/ → repo root
REPO_ROOT = Path(__file__).resolve().parents[2]
EVALS_ROOT = REPO_ROOT / "evals"
FIXTURES_ROOT = EVALS_ROOT / "fixtures"
ADVERSARIAL_ROOT = EVALS_ROOT / "adversarial"
GOLDEN_ROOT = EVALS_ROOT / "golden"
LABELS_ROOT = EVALS_ROOT / "labels"
REVIEW_ROOT = EVALS_ROOT / "review"
JUDGES_ROOT = EVALS_ROOT / "judges"
RESULTS_ROOT = EVALS_ROOT / "results"
SCRIPTS_ROOT = EVALS_ROOT / "scripts"
TESTS_ROOT = EVALS_ROOT / "tests"

STAGE_FILES = {
    "input": "input.json",
    "chunks": "chunks.json",
    "insights": "insights.json",
    "artifact": "artifact.json",
    "scores": "scores.json",
    "meta": "meta.json",
}


def fixture_dir(run_id: str) -> Path:
    return FIXTURES_ROOT / run_id


def ensure_evals_tree() -> None:
    for p in (
        FIXTURES_ROOT,
        ADVERSARIAL_ROOT,
        GOLDEN_ROOT,
        LABELS_ROOT,
        REVIEW_ROOT,
        JUDGES_ROOT,
        RESULTS_ROOT,
        SCRIPTS_ROOT,
        TESTS_ROOT,
    ):
        p.mkdir(parents=True, exist_ok=True)