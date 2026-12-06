#!/usr/bin/env bash
# One command: reset, run, report.
#
#   QOSENSE_LAB_AGENT_TOKEN=... ./benchmark.sh [repeats]
#
# Runs the full LIVE comparison on the laboratory (every scenario, every
# comparison mode, A/A noise copies of the shipped mode), then regenerates
# every published result from the raw files:
#
#   1. evaluation.compare_live   the runs (the agent resets the laboratory
#                                before each one and removes all shaping after)
#   2. evaluation.reaction_time  decision-to-APPLIED timing from this batch
#   3. evaluation.curate_replays one replay per scenario and mode, from this batch
#   4. evaluation.report_results docs/RESULTS.md
#   5. evaluation.report_claims  docs/ROUND1_CLAIMS_CHECK.md
#
# The previous published LIVE results are archived first, never overwritten.
# Needs the laboratory agent running (lab/README.md). Default 10 repeats, which
# takes about six hours on the development laptop.
set -euo pipefail

repeats="${1:-10}"
if ! [[ "$repeats" =~ ^[1-9][0-9]?$ ]]; then
  echo "repeats must be a number from 1 to 99" >&2
  exit 2
fi
if [ -z "${QOSENSE_LAB_AGENT_TOKEN:-}" ]; then
  echo "Set QOSENSE_LAB_AGENT_TOKEN to the running laboratory agent's token." >&2
  exit 2
fi

cd "$(dirname "$0")/backend"
python=".venv/bin/python"
[ -x "$python" ] || python=".venv/Scripts/python"

published="evaluation/results/mode_comparison_live.json"
started="$(date -u +%Y-%m-%dT%H:%M:%S+00:00)"
if [ -f "$published" ]; then
  archive="evaluation/results/mode_comparison_live_before_$(date -u +%Y%m%dT%H%M%SZ).json"
  cp "$published" "$archive"
  echo "Previous results archived as $archive"
fi

batch="evaluation/results/mode_comparison_live_batch.json"
"$python" -m evaluation.compare_live --repeats "$repeats" --aa --out "$batch"
finished="$(date -u +%Y-%m-%dT%H:%M:%S+00:00)"
cp "$batch" "$published"

"$python" -m evaluation.reaction_time --since "$started" --until "$finished"
"$python" -m evaluation.curate_replays --since "$started"
"$python" -m evaluation.report_results
"$python" -m evaluation.report_claims
echo "Done: docs/RESULTS.md and docs/ROUND1_CLAIMS_CHECK.md regenerated from this batch."
