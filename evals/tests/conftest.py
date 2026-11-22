"""Pytest discovery for evals/fixtures Level-1 tests."""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
EVALS_ROOT = TESTS_DIR.parent
REPO_ROOT = EVALS_ROOT.parent
FIXTURES_DIR = EVALS_ROOT / "fixtures"
LABELS_CSV = EVALS_ROOT / "labels" / "labels.csv"

# Allow `import checks` when pytest collects this folder
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from checks import load_run  # noqa: E402


def list_run_dirs() -> list[Path]:
    dirs = []
    for p in sorted(FIXTURES_DIR.iterdir()):
        if p.is_dir() and (p / "meta.json").exists():
            dirs.append(p)
    return dirs


def load_labels() -> dict[str, dict]:
    if not LABELS_CSV.exists():
        return {}
    out: dict[str, dict] = {}
    with LABELS_CSV.open(encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rid = (row.get("run_id") or "").strip()
            if rid:
                out[rid] = row
    return out


RUN_DIRS = list_run_dirs()


@pytest.fixture(scope="session")
def labels():
    return load_labels()


@pytest.fixture(scope="session")
def all_runs():
    return [load_run(d) for d in RUN_DIRS]


def pytest_generate_tests(metafunc):
    if "run_dir" in metafunc.fixturenames:
        metafunc.parametrize(
            "run_dir",
            RUN_DIRS,
            ids=[d.name for d in RUN_DIRS],
        )


@pytest.fixture
def data(run_dir):
    return load_run(run_dir)
