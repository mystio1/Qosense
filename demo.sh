#!/usr/bin/env bash
# One command per case-study scenario, as the Round 1 submission describes:
#
#   ./demo.sh iso_during_call [repeats]
#   ./demo.sh bottleneck_drop
#   ./demo.sh three_streams_gaming
#
# Runs the scenario in every comparison mode (Mode 1 no QoS, the fixed FQ-CoDel
# baseline, Mode 2 rules, Mode 3 Model 1, and Mode 4 when a Model 2 that passed
# its tests is loaded) on the real laboratory (LIVE data mode), then prints the
# measured medians. Needs
# the laboratory agent running (lab/README.md) and QOSENSE_LAB_AGENT_TOKEN set.
# Results go to backend/evaluation/results/demo_<scenario>.json, separate from
# the published comparison.
set -euo pipefail

scenario="${1:-}"
repeats="${2:-1}"
case "$scenario" in
  iso_during_call|bottleneck_drop|three_streams_gaming) ;;
  *)
    echo "usage: ./demo.sh {iso_during_call|bottleneck_drop|three_streams_gaming} [repeats]" >&2
    exit 2
    ;;
esac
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
exec "$python" -m evaluation.compare_live \
  --scenario "$scenario" --repeats "$repeats" \
  --out "evaluation/results/demo_${scenario}.json"
