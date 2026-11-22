"""Load and list golden pipeline fixtures from disk."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

FIXTURES_ROOT = Path(__file__).resolve().parent / "runs"


def get_default_fixture_id() -> str:
    from config import FIXTURE_RUN_ID
    return FIXTURE_RUN_ID or "acme_saas_v1"


def list_fixture_runs() -> List[Dict[str, Any]]:
    """Return manifest summaries for every fixture run directory."""
    if not FIXTURES_ROOT.is_dir():
        return []
    runs = []
    for path in sorted(FIXTURES_ROOT.iterdir()):
        if not path.is_dir():
            continue
        manifest_path = path / "manifest.json"
        if not manifest_path.is_file():
            continue
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            runs.append({
                "id": manifest.get("id", path.name),
                "path": str(path),
                "competitor_name": (manifest.get("competitor") or {}).get("name"),
                "description": manifest.get("description"),
                "created_at": manifest.get("created_at"),
            })
        except Exception as e:
            logger.warning(f"Skipping fixture {path.name}: {e}")
    return runs


def load_fixture_run(run_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Load a full fixture bundle.
    Returns dict with keys: manifest, sources, insights, themes, artifact, report.
    """
    rid = run_id or get_default_fixture_id()
    root = FIXTURES_ROOT / rid
    if not root.is_dir():
        raise FileNotFoundError(f"Fixture run not found: {rid} ({root})")

    def _read(name: str, default: Any = None) -> Any:
        path = root / name
        if not path.is_file():
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    data = {
        "id": rid,
        "root": str(root),
        "manifest": _read("manifest.json", {}),
        "sources": _read("sources.json", []),
        "insights": _read("insights.json", []),
        "themes": _read("themes.json", []),
        "artifact": _read("artifact.json", {}),
        "report": _read("report.json", {}),
    }
    logger.info(f"Loaded fixture run '{rid}' ({len(data['insights'])} insights, {len(data['themes'])} themes)")
    return data


def export_run_bundle(
    out_dir: Path,
    *,
    competitor: Dict[str, Any],
    sources: List[Dict[str, Any]],
    insights: List[Dict[str, Any]],
    themes: List[Dict[str, Any]],
    artifact: Optional[Dict[str, Any]] = None,
    report: Optional[Dict[str, Any]] = None,
    run_id: Optional[str] = None,
) -> Path:
    """Write a pipeline snapshot to fixtures/runs/<id>/ for proof / replay."""
    import datetime as dt

    rid = run_id or f"export_{dt.datetime.utcnow().strftime('%Y%m%d_%H%M%S')}"
    dest = out_dir if out_dir.name == rid else out_dir / rid
    dest.mkdir(parents=True, exist_ok=True)

    manifest = {
        "id": rid,
        "competitor": competitor,
        "mode": "export",
        "created_at": dt.datetime.utcnow().isoformat() + "Z",
        "description": f"Exported run for {competitor.get('name', 'unknown')}",
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (dest / "sources.json").write_text(json.dumps(sources, indent=2), encoding="utf-8")
    (dest / "insights.json").write_text(json.dumps(insights, indent=2), encoding="utf-8")
    (dest / "themes.json").write_text(json.dumps(themes, indent=2), encoding="utf-8")
    if artifact is not None:
        (dest / "artifact.json").write_text(json.dumps(artifact, indent=2), encoding="utf-8")
    if report is not None:
        (dest / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    logger.info(f"Exported fixture bundle → {dest}")
    return dest
