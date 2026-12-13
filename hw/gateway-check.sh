#!/usr/bin/env bash
# Prove that another device's traffic really is passing through this machine.
#
#     sudo ./hw/gateway-check.sh
#
# A device can be configured to use this gateway and still bypass it: the
# kernel can advise it to go direct, the setting may not have been applied, or
# the device may ignore it. Pointing at the gateway is not evidence. Counting
# the packets it forwards is.

set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Re-run with sudo." >&2
  exit 1
fi

WAN_IF="$(ip route show default | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')"
LAN_IF="${LAN_IF:-${WAN_IF}}"
MY_IP="$(ip -4 addr show "${LAN_IF}" | awk '/inet /{split($2,a,"/"); print a[1]; exit}')"
WINDOW="${WINDOW:-10}"

echo "Watching ${LAN_IF} (${MY_IP}) for ${WINDOW} seconds..."
echo

echo "forwarding enabled : $(sysctl -n net.ipv4.ip_forward)"
echo "redirects disabled : $(( 1 - $(sysctl -n net.ipv4.conf.all.send_redirects) ))"
echo

before_pkts="$(iptables -L FORWARD -v -n -x | awk '/Chain FORWARD/{getline; getline} {s+=$1} END {print s+0}')"

# Watch what is actually being routed through, by source address, excluding
# this machine's own traffic. Anything listed here is a device behind the
# gateway: these packets were received by this machine and sent on by it.
if command -v conntrack >/dev/null 2>&1; then
  timeout "${WINDOW}" conntrack -E -e NEW 2>/dev/null \
    | grep -oE 'src=[0-9.]+' | cut -d= -f2 | grep -v "^${MY_IP}$" \
    | sort | uniq -c | sort -rn > /tmp/gwsrc.txt || true
else
  # Fall back to counting with tcpdump if conntrack is not installed.
  timeout "${WINDOW}" tcpdump -i "${LAN_IF}" -n -q \
      "ip and not host ${MY_IP} and not broadcast and not multicast" 2>/dev/null \
    | grep -oE '^[0-9:.]+ IP [0-9.]+' | awk '{print $3}' | cut -d. -f1-4 \
    | sort | uniq -c | sort -rn > /tmp/gwsrc.txt || true
fi

sleep 1
after_pkts="$(iptables -L FORWARD -v -n -x | awk '/Chain FORWARD/{getline; getline} {s+=$1} END {print s+0}')"
forwarded=$(( after_pkts - before_pkts ))

echo "packets forwarded in the last ${WINDOW}s : ${forwarded}"
echo

if [[ -s /tmp/gwsrc.txt ]]; then
  echo "devices whose traffic came through here:"
  sed 's/^/  /' /tmp/gwsrc.txt | head -10
  echo
fi

if (( forwarded > 20 )); then
  echo "RESULT: traffic from another device is being forwarded by this machine."
  echo "        The gateway is in the path."
else
  cat <<EOF
RESULT: almost nothing was forwarded.

The device is probably not using this machine as its gateway. Check:
  - its gateway is set to ${MY_IP}, not the router
  - the setting was saved and the Wi-Fi reconnected
  - it is generating traffic right now, for example playing a video
EOF
  exit 1
fi

rm -f /tmp/gwsrc.txt
