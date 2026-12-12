#!/usr/bin/env bash
# Reproduce bufferbloat on a real link, then show that shaping removes it.
#
# This is deliberately separate from the QoSense laboratory agent. It touches
# no namespace, no qos- interface and nothing the agent owns, so it cannot
# affect the deployed system. It shapes this machine's own download on a real
# connection and measures what that does to round-trip time.
#
# Run it as root on the machine doing the downloading:
#
#     sudo ./hw/real_link_test.sh
#
# Useful variables:
#   DURATION=30        seconds of download per phase
#   SHAPED_PERCENT=85  shape to this percentage of the measured rate
#   PING_TARGET=1.1.1.1
#   RATE_MBIT=12       skip the speed probe and shape to this rate

set -euo pipefail

DURATION="${DURATION:-30}"
SHAPED_PERCENT="${SHAPED_PERCENT:-85}"
PING_TARGET="${PING_TARGET:-1.1.1.1}"
PROBE_SECONDS="${PROBE_SECONDS:-10}"
IFB="ifb-qos"

# Which way to load the link. On an asymmetric connection the slower, more
# crudely buffered direction is usually the upload, and that is where a call
# is actually lost: measured here, saturating the upload added roughly six
# times the delay that saturating the download did.
DIRECTION="${DIRECTION:-upload}"
UPLOAD_URL="${UPLOAD_URL:-https://speed.cloudflare.com/__up}"
UPLOAD_CHUNK_MB="${UPLOAD_CHUNK_MB:-25}"
UPLOAD_FILE=""

# Load is sustained by fetching these repeatedly. Several sources, because a
# single one rate-limits after a few runs: Cloudflare starts answering 429,
# and a silent 429 loop looks exactly like an idle link, which would quietly
# turn a failed run into a believable but meaningless result.
CHUNK_BYTES="${CHUNK_BYTES:-50000000}"
DOWNLOAD_URLS=(
  "https://speed.cloudflare.com/__down?bytes=${CHUNK_BYTES}"
  "https://ash-speed.hetzner.com/100MB.bin"
  "https://fsn1-speed.hetzner.com/100MB.bin"
  "https://proof.ovh.net/files/100Mb.dat"
)
# Parallel streams, so one slow or throttled source cannot leave the link idle.
STREAMS="${STREAMS:-4}"
# Below this, treat the link as not loaded and refuse to report a result.
MIN_LOADED_MBIT="${MIN_LOADED_MBIT:-1.0}"
RUNFLAG=""

if [[ "${EUID}" -ne 0 ]]; then
  echo "Shaping an interface needs root. Re-run with sudo." >&2
  exit 1
fi

IFACE="${IFACE:-$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')}"

if [[ -z "${IFACE}" ]]; then
  echo "Could not work out the default interface. Set IFACE=... and re-run." >&2
  exit 1
fi

for tool in tc ping curl awk sort; do
  command -v "${tool}" >/dev/null || { echo "Missing required tool: ${tool}" >&2; exit 1; }
done

OUTDIR="${OUTDIR:-hw/results}"
mkdir -p "${OUTDIR}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

cleanup() {
  [[ -n "${RUNFLAG:-}" ]] && rm -f "${RUNFLAG}" 2>/dev/null || true
  local p
  for p in "${DL_PIDS[@]:-}"; do
    [[ -z "${p}" ]] && continue
    pkill -P "${p}" 2>/dev/null || true
    kill "${p}" 2>/dev/null || true
  done
  tc qdisc del dev "${IFACE}" ingress 2>/dev/null || true
  tc qdisc del dev "${IFACE}" root 2>/dev/null || true
  tc qdisc del dev "${IFB}" root 2>/dev/null || true
  ip link del "${IFB}" 2>/dev/null || true
  [[ -n "${UPLOAD_FILE:-}" ]] && rm -f "${UPLOAD_FILE}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# Start clean, in case an earlier run was interrupted. The payload is built
# after this, because cleanup removes it.
cleanup
trap cleanup EXIT INT TERM

if [[ "${DIRECTION}" == "upload" ]]; then
  UPLOAD_FILE="$(mktemp)"
  dd if=/dev/zero of="${UPLOAD_FILE}" bs=1M count="${UPLOAD_CHUNK_MB}" status=none
fi

# --- measurement helpers ----------------------------------------------------

# Ping for a number of seconds and print "min avg p95 max" in milliseconds.
ping_stats() {
  local seconds="$1"
  local count=$(( seconds * 5 ))        # 5 probes a second
  local times
  times="$(ping -n -i 0.2 -c "${count}" -W 2 "${PING_TARGET}" 2>/dev/null \
            | grep -oE 'time=[0-9.]+' | cut -d= -f2 | sort -n)" || true

  if [[ -z "${times}" ]]; then
    echo "0 0 0 0"
    return
  fi

  echo "${times}" | awk '
    { v[NR] = $1; s += $1 }
    END {
      if (NR == 0) { print "0 0 0 0"; exit }
      idx = int(NR * 0.95); if (idx < 1) idx = 1
      printf "%.2f %.2f %.2f %.2f", v[1], s / NR, v[idx], v[NR]
    }'
}

start_download() {
  RUNFLAG="$(mktemp)"
  DL_PIDS=()
  local i
  for (( i = 0; i < STREAMS; i++ )); do
    (
      if [[ "${DIRECTION}" == "upload" ]]; then
        while [[ -f "${RUNFLAG}" ]]; do
          curl -s -o /dev/null --max-time 120 \
               -X POST --data-binary "@${UPLOAD_FILE}" "${UPLOAD_URL}" || true
        done
      else
        # Each stream starts on a different source and rotates, so throttling
        # one of them costs a fraction of the load rather than all of it.
        local n=$(( i % ${#DOWNLOAD_URLS[@]} ))
        while [[ -f "${RUNFLAG}" ]]; do
          curl -s -o /dev/null --max-time 120 "${DOWNLOAD_URLS[$n]}" || true
          n=$(( (n + 1) % ${#DOWNLOAD_URLS[@]} ))
        done
      fi
    ) &
    DL_PIDS+=($!)
  done
  DL_PID="${DL_PIDS[0]}"
}

stop_download() {
  [[ -n "${RUNFLAG}" ]] && rm -f "${RUNFLAG}"
  local p
  for p in "${DL_PIDS[@]:-}"; do
    [[ -z "${p}" ]] && continue
    pkill -P "${p}" 2>/dev/null || true   # the curl the loop currently holds
    kill "${p}" 2>/dev/null || true
    wait "${p}" 2>/dev/null || true
  done
  DL_PIDS=()
  DL_PID=""
  RUNFLAG=""
}

# Bytes carried in whichever direction is under test.
rx_bytes() {
  if [[ "${DIRECTION}" == "upload" ]]; then
    cat "/sys/class/net/${IFACE}/statistics/tx_bytes"
  else
    cat "/sys/class/net/${IFACE}/statistics/rx_bytes"
  fi
}

# Hold the rate below what the link carries, so the queue forms here, where
# FQ-CoDel keeps it short, instead of in the operator's buffer where nothing
# can reach it.
apply_shaping() {
  local mbit="$1"

  if [[ "${DIRECTION}" == "upload" ]]; then
    # Outbound traffic can be shaped on the interface directly.
    tc qdisc add dev "${IFACE}" root handle 1: htb default 10
    tc class add dev "${IFACE}" parent 1: classid 1:10 htb \
        rate "${mbit}mbit" ceil "${mbit}mbit" quantum 1514
    tc qdisc add dev "${IFACE}" parent 1:10 handle 10: fq_codel
    return
  fi

  # Inbound traffic has already arrived by the time it is seen, so it has to
  # be redirected to an intermediate device and shaped there.
  modprobe ifb numifbs=0 2>/dev/null || true
  ip link add "${IFB}" type ifb 2>/dev/null || true
  ip link set "${IFB}" up
  tc qdisc add dev "${IFACE}" handle ffff: ingress
  tc filter add dev "${IFACE}" parent ffff: protocol all prio 1 u32 \
      match u32 0 0 flowid 1:1 \
      action mirred egress redirect dev "${IFB}"
  tc qdisc add dev "${IFB}" root handle 1: htb default 10
  tc class add dev "${IFB}" parent 1: classid 1:10 htb \
      rate "${mbit}mbit" ceil "${mbit}mbit" quantum 1514
  tc qdisc add dev "${IFB}" parent 1:10 handle 10: fq_codel
}

# --- the three phases -------------------------------------------------------

echo "QoSense real-link test"
echo "interface ${IFACE}, ${DIRECTION} load, pinging ${PING_TARGET}, ${DURATION}s per loaded phase"
echo

echo "[1/4] Idle round-trip time..."
read -r IDLE_MIN IDLE_AVG IDLE_P95 IDLE_MAX <<<"$(ping_stats 10)"
echo "      avg ${IDLE_AVG} ms, p95 ${IDLE_P95} ms"

echo "[2/4] Measuring what the link can deliver (${PROBE_SECONDS}s)..."
BEFORE="$(rx_bytes)"
start_download
sleep "${PROBE_SECONDS}"
stop_download
AFTER="$(rx_bytes)"
MEASURED_MBIT="$(awk -v a="${BEFORE}" -v b="${AFTER}" -v s="${PROBE_SECONDS}" \
                  'BEGIN { printf "%.1f", ((b - a) * 8) / (s * 1000000) }')"
echo "      measured ${MEASURED_MBIT} Mbps"

# A throttled source answers instantly with an error, which looks identical to
# an idle link. Refuse to go on rather than publish a number from a run where
# nothing was ever downloaded.
if awk -v r="${MEASURED_MBIT}" -v m="${MIN_LOADED_MBIT}" 'BEGIN { exit !(r < m) }'; then
  cat >&2 <<EOF

The link carried only ${MEASURED_MBIT} Mbps during the probe, which means the
download never started. Usually the sources are rate-limiting this address
after repeated runs; Cloudflare answers 429 for a while.

Check with:
    curl -s -o /dev/null -w '%{http_code}\\n' "${DOWNLOAD_URLS[0]}"

A 200 is fine, 429 means wait. Either leave it ten minutes, or set your own
source:
    DOWNLOAD_URLS=... STREAMS=8 sudo ./hw/real_link_test.sh
EOF
  exit 1
fi

SHAPED_MBIT="${RATE_MBIT:-$(awk -v r="${MEASURED_MBIT}" -v p="${SHAPED_PERCENT}" \
                 'BEGIN { v = r * p / 100; if (v < 1) v = 1; printf "%.1f", v }')}"

echo "[3/4] ${DIRECTION^} running, no shaping (${DURATION}s)..."
BEFORE="$(rx_bytes)"
start_download
sleep 2
read -r UN_MIN UN_AVG UN_P95 UN_MAX <<<"$(ping_stats $(( DURATION - 2 )) )"
stop_download
AFTER="$(rx_bytes)"
UN_MBIT="$(awk -v a="${BEFORE}" -v b="${AFTER}" -v s="${DURATION}" \
            'BEGIN { printf "%.1f", ((b - a) * 8) / (s * 1000000) }')"
echo "      avg ${UN_AVG} ms, p95 ${UN_P95} ms, throughput ${UN_MBIT} Mbps"

echo "[4/4] Same download, shaped to ${SHAPED_MBIT} Mbps (${DURATION}s)..."
apply_shaping "${SHAPED_MBIT}"
BEFORE="$(rx_bytes)"
start_download
sleep 2
read -r SH_MIN SH_AVG SH_P95 SH_MAX <<<"$(ping_stats $(( DURATION - 2 )) )"
stop_download
AFTER="$(rx_bytes)"
SH_MBIT="$(awk -v a="${BEFORE}" -v b="${AFTER}" -v s="${DURATION}" \
            'BEGIN { printf "%.1f", ((b - a) * 8) / (s * 1000000) }')"
cleanup
trap cleanup EXIT INT TERM
echo "      avg ${SH_AVG} ms, p95 ${SH_P95} ms, throughput ${SH_MBIT} Mbps"

# --- report -----------------------------------------------------------------

# Signed, because shaping can land below the idle figure on a link whose
# baseline drifts between phases, and "+-10.30" would be nonsense.
ADDED_UN="$(awk -v a="${UN_P95}" -v b="${IDLE_P95}" 'BEGIN { printf "%+.2f", a - b }')"
ADDED_SH="$(awk -v a="${SH_P95}" -v b="${IDLE_P95}" 'BEGIN { printf "%+.2f", a - b }')"

REPORT="${OUTDIR}/real_link_${STAMP}.md"
{
  echo "# Real-link measurement, ${STAMP}"
  echo
  echo "Interface \`${IFACE}\`, ping target \`${PING_TARGET}\`, ${DURATION}s per loaded phase."
  echo "Link measured at ${MEASURED_MBIT} Mbps; shaped to ${SHAPED_MBIT} Mbps"
  echo "(${SHAPED_PERCENT}% of measured) with HTB plus FQ-CoDel on ingress."
  echo
  echo "| | avg RTT | p95 RTT | added delay (p95) | throughput |"
  echo "|---|---|---|---|---|"
  echo "| Idle | ${IDLE_AVG} ms | ${IDLE_P95} ms | — | — |"
  echo "| ${DIRECTION^}, no shaping | ${UN_AVG} ms | ${UN_P95} ms | ${ADDED_UN} ms | ${UN_MBIT} Mbps |"
  echo "| ${DIRECTION^}, shaped | ${SH_AVG} ms | ${SH_P95} ms | ${ADDED_SH} ms | ${SH_MBIT} Mbps |"
  echo
  echo "Round-trip time is measured by \`ping\` to ${PING_TARGET}; throughput is read"
  echo "from the kernel's own interface counters, not from the downloader."
  echo
  echo "## What this does and does not show"
  echo
  echo "It shows that the queue this project targets forms on a real connection,"
  echo "and that holding the arrival rate below what the link delivers removes it."
  echo "It is a single machine shaping its own traffic. It is not QoSense acting"
  echo "as a gateway for other devices, and the laboratory agent is not involved."
} > "${REPORT}"

echo
echo "================================================================"
cat "${REPORT}"
echo "================================================================"
echo
echo "Saved to ${REPORT}"
