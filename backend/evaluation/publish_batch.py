"""Publish one combined LIVE batch as the two files the reports and API read.

The final batch (7 December 2026) measured every mode, the CAKE baselines and
the A/A copies together, in one interleaved session. The report and the
dashboard read the main comparison from ``mode_comparison_live.json`` and the
CAKE table from ``mode_comparison_live_cake.json``. This script splits the
combined file into those two without changing any run: each published file
holds a subset of the combined file's runs and their recorded summaries.

    python -m evaluation.publish_batch evaluation/results/mode_comparison_live_final.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

RESULTS = Path("evaluation/results")
CAKE_MODES = ("FIXED_CAKE", "ADAPTIVE_CAKE")
# The CAKE table also shows two modes from the main comparison, as anchors.
CAKE_TABLE_MODES = ("FIXED_SHAPING", "CLASSIFIER_ONLY", *CAKE_MODES)


def _subset(batch: dict[str, Any], modes: tuple[str, ...], keep_aa: bool) -> dict[str, Any]:
    runs = [
        r for r in batch["runs"] if r["mode"] in modes and (keep_aa or not r.get("aa_replicate"))
    ]
    summary = {
        sid: {m: cells[m] for m in cells if m in modes} for sid, cells in batch["summary"].items()
    }
    out = {k: v for k, v in batch.items() if k not in ("runs", "summary", "_source")}
    out["summary"] = summary
    out["runs"] = runs
    if not keep_aa:
        out["aa_noise"] = {sid: None for sid in batch["summary"]}
    out["published_from"] = batch["_source"]
    return out


def split(batch: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The main comparison (every non-CAKE mode, A/A kept) and the CAKE table."""
    main_modes = tuple(
        m for cells in batch["summary"].values() for m in cells if m not in CAKE_MODES
    )
    main_modes = tuple(dict.fromkeys(main_modes))
    return _subset(batch, main_modes, keep_aa=True), _subset(batch, CAKE_TABLE_MODES, keep_aa=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("batch", type=Path)
    args = parser.parse_args()
    batch = json.loads(args.batch.read_text(encoding="utf-8"))
    batch["_source"] = args.batch.name
    live, cake = split(batch)
    for name, data in (
        ("mode_comparison_live.json", live),
        ("mode_comparison_live_cake.json", cake),
    ):
        (RESULTS / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {RESULTS / name}: {len(data['runs'])} runs")


if __name__ == "__main__":
    main()
