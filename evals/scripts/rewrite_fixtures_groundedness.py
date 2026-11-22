#!/usr/bin/env python3
"""
Rewrite eval fixture insights/artifacts using product groundedness gates
(content filter + citation validator + thin-input caps). Updates files on
disk so Level-1 taxonomy tests can drop xfails.

  PYTHONPATH=backend:evals/tests python evals/scripts/rewrite_fixtures_groundedness.py
  PYTHONPATH=backend:evals/tests python evals/scripts/rewrite_fixtures_groundedness.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

EVALS = Path(__file__).resolve().parents[1]
REPO = EVALS.parent
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(EVALS / "tests"))
sys.path.insert(0, str(EVALS / "scripts"))

from checks import load_run, SEVERELY_THIN_CHARS, total_chunk_chars  # noqa: E402
from run_baseline import apply_product_gates  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--run-id", action="append", default=[])
    args = p.parse_args()

    fixtures = EVALS / "fixtures"
    dirs = (
        [fixtures / r for r in args.run_id]
        if args.run_id
        else sorted(d for d in fixtures.iterdir() if d.is_dir() and (d / "meta.json").exists())
    )

    for d in dirs:
        data = load_run(d)
        fixed = apply_product_gates(data)
        insights_path = d / "insights.json"
        artifact_path = d / "artifact.json"
        chunks_path = d / "chunks.json"

        insights_payload = json.loads(insights_path.read_text(encoding="utf-8"))
        insights_payload["insights"] = fixed["insights"]
        insights_payload["themes"] = fixed["themes"]

        art = fixed.get("artifact") or {}
        chars = total_chunk_chars(fixed)
        thin = (not fixed["chunks"]) or chars < SEVERELY_THIN_CHARS
        caps = fixed.get("thin_input_caps") or {}

        print(
            f"{d.name}: insights {len(data['insights'])}→{len(fixed['insights'])} "
            f"themes {len(data['themes'])}→{len(fixed['themes'])} "
            f"chunks {len(data['chunks'])}→{len(fixed['chunks'])} "
            f"thin={thin} capped={caps.get('capped')}"
        )

        if args.dry_run:
            continue

        insights_path.write_text(
            json.dumps(insights_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        if thin and artifact_path.exists():
            existing = json.loads(artifact_path.read_text(encoding="utf-8"))
            existing["content"] = art.get("content") or existing.get("content")
            existing["citations"] = art.get("citations", [])
            existing["flagged"] = True
            artifact_path.write_text(
                json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        if chunks_path.exists() and fixed["chunks"] != data["chunks"]:
            cp = json.loads(chunks_path.read_text(encoding="utf-8"))
            keep_ids = {c.get("chunk_id") for c in fixed["chunks"]}
            cp["chunks"] = [c for c in (cp.get("chunks") or []) if c.get("chunk_id") in keep_ids]
            chunks_path.write_text(
                json.dumps(cp, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )


if __name__ == "__main__":
    main()
