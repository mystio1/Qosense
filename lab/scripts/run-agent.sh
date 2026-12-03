#!/usr/bin/env bash
# Start the QoSense laboratory agent.
#
# Runs on the privileged Ubuntu host only. Binds to the loopback address, so
# the agent is reachable from this machine and from nothing else.
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ "${EUID}" -ne 0 ]]; then
  echo "The laboratory agent needs network-administration capability. Run it with sudo." >&2
  exit 1
fi

if [[ -z "${QOSENSE_LAB_AGENT_TOKEN:-}" && "${QOSENSE_LAB_AGENT_ALLOW_NO_TOKEN:-}" != "yes" ]]; then
  echo "Set QOSENSE_LAB_AGENT_TOKEN, or set QOSENSE_LAB_AGENT_ALLOW_NO_TOKEN=yes for local development." >&2
  exit 1
fi

HOST="${QOSENSE_LAB_AGENT_HOST:-127.0.0.1}"
PORT="${QOSENSE_LAB_AGENT_PORT:-8100}"

# The agent needs FastAPI and uvicorn, which live in the virtual environment,
# not in the system interpreter. Running it as root makes that easy to get
# wrong: "sudo python3" is the system interpreter, which has neither.
PYTHON="${QOSENSE_LAB_PYTHON:-.venv/bin/python}"

if [[ ! -x "${PYTHON}" ]]; then
  echo "No interpreter at ${PYTHON}. Create it with:" >&2
  echo "    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

if ! "${PYTHON}" -c "import uvicorn, fastapi" 2>/dev/null; then
  echo "${PYTHON} cannot import uvicorn and fastapi. Install them with:" >&2
  echo "    ${PYTHON} -m pip install -r requirements.txt" >&2
  exit 1
fi

exec "${PYTHON}" -m uvicorn agent.service:app --host "${HOST}" --port "${PORT}" --log-level info
