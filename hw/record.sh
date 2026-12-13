#!/usr/bin/env bash
# Run a command and keep a transcript of it as evidence.
#
#     sudo ./hw/record.sh gateway-up   ./hw/gateway-up.sh
#     sudo ./hw/record.sh gateway-check ./hw/gateway-check.sh
#     sudo ./hw/record.sh shaped-run   ./hw/real_link_test.sh
#
# Writes hw/proof/<label>-<timestamp>.log containing the command, its full
# output, and the state of the machine's networking at the time. A screenshot
# shows what a terminal looked like; this shows what the machine was actually
# doing, and can be checked by someone who was not there.
#
# Transcripts under hw/proof/ are committed on purpose. Take screenshots as
# well if you want them, but the transcript is the record.

set -uo pipefail

LABEL="${1:?usage: record.sh <label> <command...>}"
shift
[[ $# -gt 0 ]] || { echo "usage: record.sh <label> <command...>" >&2; exit 1; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUTDIR="${ROOT}/hw/proof"
mkdir -p "${OUTDIR}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
LOG="${OUTDIR}/${LABEL}-${STAMP}.log"

{
  echo "# ${LABEL}"
  echo "when     : $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
  echo "host     : $(hostname)"
  echo "kernel   : $(uname -sr)"
  echo "command  : $*"
  echo
  echo "## addresses"
  ip -brief -4 addr show 2>/dev/null | grep -v '^lo'
  echo
  echo "## routes"
  ip route show
  echo
  echo "## queueing disciplines"
  for i in $(ip -brief link show | awk '{print $1}' | cut -d@ -f1 | grep -v '^lo$'); do
    printf '%s: %s\n' "$i" "$(tc qdisc show dev "$i" 2>/dev/null | head -1)"
  done
  echo
  echo "## forwarding"
  echo "ip_forward     = $(sysctl -n net.ipv4.ip_forward 2>/dev/null)"
  echo "send_redirects = $(sysctl -n net.ipv4.conf.all.send_redirects 2>/dev/null)"
  echo
  echo "## output of: $*"
  echo "----------------------------------------------------------------"
} > "${LOG}"

# Run it, showing output live and appending the same to the transcript.
"$@" 2>&1 | tee -a "${LOG}"
STATUS="${PIPESTATUS[0]}"

{
  echo "----------------------------------------------------------------"
  echo "exit status: ${STATUS}"
} >> "${LOG}"

echo
echo "Transcript: ${LOG}"
exit "${STATUS}"
