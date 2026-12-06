"""Choose the recordings published for replay: one per scenario and mode.

Every LIVE run is recorded under ``recordings/`` (not committed). This copies
the earliest complete recording of each case-study scenario in each mode into
``replays/``, the curated set that is committed and offered first, so a
deployment with no laboratory can still show real recorded runs. Earliest, not
best: picking the most flattering run would turn a replay into an advert.
``--since`` restricts the choice to one batch, so the published replays come
from the same batch as the published results.

    python -m evaluation.curate_replays [--since 2026-12-03T20:44:00] [--dry-run]
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from app.config import Settings
from app.replay.recording import SUFFIX, RecordingLibrary

SCENARIOS = ("iso_during_call", "bottleneck_drop", "three_streams_gaming")
MODES = (
    "NO_QOS",
    "FIXED_SHAPING",
    "FIXED_CAKE",
    "ADAPTIVE_CAKE",
    "TRADITIONAL_ADAPTIVE",
    "CLASSIFIER_ONLY",
    "FULL_QOSENSE",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--since", default="", help="Only recordings made at or after this UTC time (ISO 8601)."
    )
    args = parser.parse_args()

    settings = Settings()
    source = Path(settings.recordings_dir)
    target = Path(settings.curated_replays_dir)
    library = RecordingLibrary(None, source)
    recordings = [r for r in library.list() if r["complete"]]

    chosen = []
    for scenario in SCENARIOS:
        for mode in MODES:
            candidates = sorted(
                (
                    r for r in recordings
                    if r["scenario_id"] == scenario and r["mode"] == mode
                    and (r["recorded_at"] or "") >= args.since
                ),
                key=lambda r: r["recorded_at"] or "",
            )
            if candidates:
                chosen.append(candidates[0])
            else:
                print(f"  no complete recording for {scenario} / {mode}")

    if not args.dry_run:
        target.mkdir(parents=True, exist_ok=True)
        for old in target.glob(f"*{SUFFIX}"):
            old.unlink()
    for entry in chosen:
        name = entry["recording_id"] + SUFFIX
        size_kb = (source / name).stat().st_size / 1024
        print(f"  {entry['scenario_id']:<22} {entry['mode']:<22} {entry['recorded_at']}  "
              f"{size_kb:6.0f} KB  {name}")
        if not args.dry_run:
            shutil.copy2(source / name, target / name)
    print(f"{'would copy' if args.dry_run else 'copied'} {len(chosen)} recordings to {target}")


if __name__ == "__main__":
    main()
