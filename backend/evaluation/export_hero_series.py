"""Export the delay series behind the dashboard's Home chart.

The Home page opens with one chart: the extra delay a video call saw during a
real laboratory run, without QoSense and with QoSense (Mode 3), as a large
download starts. Both lines come from the two curated recordings in
``backend/replays``; nothing is smoothed, resampled or invented. Each point is
the ``added_delay_ms`` of one recorded metrics frame (about one per second).

The output names its source recordings, their timestamps and the scenario's
download start time, so the chart can say exactly where its data came from.

Usage (from ``backend/``)::

    python -m evaluation.export_hero_series

Writes ``frontend/src/data/hero_series.json``.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
REPLAYS = BACKEND / "replays"
OUTPUT = BACKEND.parent / "frontend" / "src" / "data" / "hero_series.json"

SCENARIO = "iso_during_call"
MODES = {"without": "no_qos", "with": "classifier_only"}


def _recording(mode_slug: str) -> Path:
    matches = sorted(REPLAYS.glob(f"*-{SCENARIO}-{mode_slug}-*.jsonl.gz"))
    if not matches:
        raise SystemExit(f"No curated recording for {SCENARIO} / {mode_slug} in {REPLAYS}")
    return matches[-1]


def _series(path: Path) -> dict[str, Any]:
    header: dict[str, Any] = {}
    points: list[list[float | None]] = []
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            if record["kind"] == "header":
                header = record
            elif record["kind"] == "frame":
                snapshot = record["view"].get("latest_snapshot") or {}
                delay = snapshot.get("added_delay_ms")
                value = None if delay is None else round(float(delay), 1)
                points.append([round(float(record["t"]), 1), value])
    config = header.get("config", {})
    return {
        "recording_id": header.get("recording_id"),
        "recorded_at": header.get("recorded_at"),
        "data_mode": header.get("data_mode"),
        "mode": config.get("mode"),
        "duration_seconds": config.get("duration_seconds"),
        "download_start_seconds": config.get("parameters", {}).get("download_start_after_seconds"),
        "points": points,
    }


def main() -> None:
    lines = {key: _series(_recording(slug)) for key, slug in MODES.items()}
    first = lines["without"]
    payload = {
        "metric": "added_delay_ms",
        "metric_label": "Extra delay on the video call (ms)",
        "scenario_id": SCENARIO,
        "download_start_seconds": first["download_start_seconds"],
        "duration_seconds": first["duration_seconds"],
        "source": (
            "Two recorded runs on the Ubuntu Linux laboratory: real traffic and real Linux "
            "traffic control over an emulated 100 Mbps link."
        ),
        "lines": lines,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT} ({sum(len(v['points']) for v in lines.values())} points)")


if __name__ == "__main__":
    main()
