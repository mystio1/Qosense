#!/usr/bin/env bash
# A live, filmable version of the real-link test.
#
# The laptop is the heavy downloader. Another device on the same connection is
# on a video call. This script waits for you between phases, so the camera can
# follow what happens: the call degrades when the download is unshaped, and
# recovers when the arrival rate is held below what the link delivers.
#
#     sudo ./hw/demo_live.sh
#
# Keep the terminal in shot. The ping line scrolling beside the call is what
# ties the two together for whoever is watching.

set -euo pipefail

PING_TARGET="${PING_TARGET:-1.1.1.1}"
# Upload by default: on an asymmetric link that is the direction that actually
# breaks a call. See docs/HARDWARE_RESULTS.md.
DIRECTION="${DIRECTION:-upload}"
UPLOAD_URL="${UPLOAD_URL:-https://speed.cloudflare.com/__up}"
UPLOAD_CHUNK_MB="${UPLOAD_CHUNK_MB:-25}"
UPLOAD_FILE=""
SHAPED_PERCENT="${SHAPED_PERCENT:-85}"
STREAMS="${STREAMS:-4}"
IFB="ifb-qos"
CHUNK_BYTES="${CHUNK_BYTES:-50000000}"

DOWNLOAD_URLS=(
  "https://speed.cloudflare.com/__down?bytes=${CHUNK_BYTES}"
  "https://ash-speed.hetzner.com/100MB.bin"
  "https://fsn1-speed.hetzner.com/100MB.bin"
  "https://proof.ovh.net/files/100Mb.dat"
)

if [[ "${EUID}" -ne 0 ]]; then
  echo "Shaping an interface needs root. Re-run with sudo." >&2
  exit 1
fi

IFACE="${IFACE:-$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')}"
[[ -z "${IFACE}" ]] && { echo "Could not find the default interface. Set IFACE=..." >&2; exit 1; }

RUNFLAG=""
DL_PIDS=()
PING_PID=""

cleanup() {
  [[ -n "${RUNFLAG}" ]] && rm -f "${RUNFLAG}" 2>/dev/null || true
  local p
  for p in "${DL_PIDS[@]:-}"; do
    [[ -z "${p}" ]] && continue
    pkill -P "${p}" 2>/dev/null || true
    kill "${p}" 2>/dev/null || true
  done
  DL_PIDS=()
  [[ -n "${PING_PID}" ]] && kill "${PING_PID}" 2>/dev/null || true
  PING_PID=""
  tc qdisc del dev "${IFACE}" ingress 2>/dev/null || true
  tc qdisc del dev "${IFACE}" root 2>/dev/null || true
  tc qdisc del dev "${IFB}" root 2>/dev/null || true
  ip link del "${IFB}" 2>/dev/null || true
  [[ -n "${UPLOAD_FILE:-}" ]] && rm -f "${UPLOAD_FILE}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM
cleanup
trap cleanup EXIT INT TERM

# Built after the opening cleanup, which removes it.
if [[ "${DIRECTION}" == "upload" ]]; then
  UPLOAD_FILE="$(mktemp)"
  dd if=/dev/zero of="${UPLOAD_FILE}" bs=1M count="${UPLOAD_CHUNK_MB}" status=none
fi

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
        local n=$(( i % ${#DOWNLOAD_URLS[@]} ))
        while [[ -f "${RUNFLAG}" ]]; do
          curl -s -o /dev/null --max-time 120 "${DOWNLOAD_URLS[$n]}" || true
          n=$(( (n + 1) % ${#DOWNLOAD_URLS[@]} ))
        done
      fi
    ) &
    DL_PIDS+=($!)
  done
}

stop_download() {
  [[ -n "${RUNFLAG}" ]] && rm -f "${RUNFLAG}"
  local p
  for p in "${DL_PIDS[@]:-}"; do
    [[ -z "${p}" ]] && continue
    pkill -P "${p}" 2>/dev/null || true
    kill "${p}" 2>/dev/null || true
    wait "${p}" 2>/dev/null || true
  done
  DL_PIDS=()
  RUNFLAG=""
}

rx_bytes() {
  if [[ "${DIRECTION}" == "upload" ]]; then
    cat "/sys/class/net/${IFACE}/statistics/tx_bytes"
  else
    cat "/sys/class/net/${IFACE}/statistics/rx_bytes"
  fi
}

measure_rate() {
  local a b
  a="$(rx_bytes)"; sleep 4; b="$(rx_bytes)"
  awk -v a="${a}" -v b="${b}" 'BEGIN { printf "%.1f", ((b - a) * 8) / (4 * 1000000) }'
}

apply_shaping() {
  local mbit="$1"
  if [[ "${DIRECTION}" == "upload" ]]; then
    tc qdisc add dev "${IFACE}" root handle 1: htb default 10
    tc class add dev "${IFACE}" parent 1: classid 1:10 htb \
        rate "${mbit}mbit" ceil "${mbit}mbit" quantum 1514
    tc qdisc add dev "${IFACE}" parent 1:10 handle 10: fq_codel
    return
  fi
  modprobe ifb numifbs=0 2>/dev/null || true
  ip link add "${IFB}" type ifb 2>/dev/null || true
  ip link set "${IFB}" up
  tc qdisc add dev "${IFACE}" handle ffff: ingress
  tc filter add dev "${IFACE}" parent ffff: protocol all prio 1 u32 \
      match u32 0 0 flowid 1:1 action mirred egress redirect dev "${IFB}"
  tc qdisc add dev "${IFB}" root handle 1: htb default 10
  tc class add dev "${IFB}" parent 1: classid 1:10 htb rate "${mbit}mbit" ceil "${mbit}mbit" quantum 1514
  tc qdisc add dev "${IFB}" parent 1:10 handle 10: fq_codel
}

remove_shaping() {
  tc qdisc del dev "${IFACE}" ingress 2>/dev/null || true
  tc qdisc del dev "${IFACE}" root 2>/dev/null || true
  tc qdisc del dev "${IFB}" root 2>/dev/null || true
  ip link del "${IFB}" 2>/dev/null || true
}

pause_for() {
  echo
  echo ">>> $1"
  echo ">>> Press Enter to continue."
  read -r _ || true
  echo
}

cat <<BANNER
=================================================================
 QoSense live demonstration

 This machine will download as fast as the link allows. On a fast
 cellular connection that is roughly a gigabyte a minute, so keep
 each phase short and watch your allowance.

 Before starting: the other phone should be on a video call, on
 the SAME connection as this machine.
=================================================================
BANNER

pause_for "Phase 1 of 3: idle. The call should be clear."

# Ping runs from here on, so the terminal shows the link's state on camera.
ping -n -i 0.3 "${PING_TARGET}" | awk -F'time=' '/time=/ {split($2,t," "); printf "  rtt %s ms\n", t[1]; fflush()}' &
PING_PID=$!
sleep 8

pause_for "Phase 2 of 3: saturate the ${DIRECTION}, UNSHAPED. Watch the call break up."

start_download
sleep 6
RATE="$(measure_rate)"
echo
echo "  ...link carrying ${RATE} Mbps, no shaping. Latency should be climbing."
echo

pause_for "Phase 3 of 3: turn shaping ON. The transfer keeps running."

SHAPED="$(awk -v r="${RATE}" -v p="${SHAPED_PERCENT}" \
          'BEGIN { v = r * p / 100; if (v < 1) v = 1; printf "%.1f", v }')"
apply_shaping "${SHAPED}"
echo
echo "  ...shaped to ${SHAPED} Mbps. Latency should drop and the call recover."
echo

pause_for "Finish: stop the download and remove shaping."

stop_download
remove_shaping
kill "${PING_PID}" 2>/dev/null || true
PING_PID=""

echo
echo "Done. Everything has been removed; the interface is back to normal."
echo "Run ./hw/real_link_test.sh for the measured version of this."
