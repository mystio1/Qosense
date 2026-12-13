#!/usr/bin/env bash
# Turn this machine into a gateway for other devices on the same network.
#
# The machine sits on the router's network over Ethernet. A device on the same
# network is pointed at this machine as its gateway, so its traffic arrives
# here, is forwarded to the router, and comes back the same way. Every packet
# belonging to that device passes through this machine and can be shaped.
#
#     sudo ./hw/gateway-up.sh            # become a gateway, no shaping yet
#     sudo ./hw/gateway-up.sh --shape 20 # and hold throughput to 20 Mbit/s
#
# Undo everything with ./hw/gateway-down.sh.
#
# This is separate from the laboratory agent. It touches no namespace and no
# qos- interface, so it cannot disturb the deployed system.

set -euo pipefail

SHAPE_MBIT=""
if [[ "${1:-}" == "--shape" ]]; then
  SHAPE_MBIT="${2:?--shape needs a rate in Mbit/s}"
fi

if [[ "${EUID}" -ne 0 ]]; then
  echo "Becoming a gateway needs root. Re-run with sudo." >&2
  exit 1
fi

missing=()
for tool in iptables tc; do
  command -v "${tool}" >/dev/null || missing+=("${tool}")
done
if (( ${#missing[@]} )); then
  echo "Missing: ${missing[*]}" >&2
  echo "    sudo apt update && sudo apt install -y iptables iproute2 conntrack tcpdump" >&2
  exit 1
fi

# WSL2 sits behind a private virtual network, so no other device on the real
# network can send it anything. A gateway has to be reachable by the devices
# it serves: use a virtual machine with a bridged adapter instead.
if grep -qi microsoft /proc/version 2>/dev/null; then
  cat >&2 <<'EOF'
This looks like WSL2, which cannot act as a gateway for other devices: its
address is on a private virtual network that nothing else on the real network
can reach.

Use the VirtualBox machine instead, with its adapter set to Bridged so it
takes an address from the router directly.
EOF
  exit 1
fi

# The interface carrying the default route is the way out.
WAN_IF="$(ip route show default | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')"
GATEWAY_IP="$(ip route show default | awk '{for(i=1;i<=NF;i++) if($i=="via") {print $(i+1); exit}}')"
LAN_IF="${LAN_IF:-${WAN_IF}}"
MY_IP="$(ip -4 addr show "${LAN_IF}" | awk '/inet /{split($2,a,"/"); print a[1]; exit}')"
SUBNET="$(ip -4 route show dev "${LAN_IF}" proto kernel | awk '{print $1; exit}')"

if [[ -z "${WAN_IF}" || -z "${MY_IP}" ]]; then
  echo "No default route or no address on ${LAN_IF}. Is the cable plugged in?" >&2
  exit 1
fi

echo "interface      : ${LAN_IF}"
echo "this machine   : ${MY_IP}"
echo "router         : ${GATEWAY_IP:-unknown}"
echo "network        : ${SUBNET:-unknown}"
echo

# Forwarding: without this the kernel drops anything not addressed to us.
sysctl -qw net.ipv4.ip_forward=1

# Traffic arrives and leaves on the same interface, so the kernel would
# helpfully tell the device "that router is on your own network, go direct".
# The device would then bypass this machine entirely and the gateway would
# quietly stop being in the path. Refuse to send those redirects.
sysctl -qw net.ipv4.conf.all.send_redirects=0
sysctl -qw "net.ipv4.conf.${LAN_IF}.send_redirects=0" 2>/dev/null || true

# Reverse-path filtering drops the forwarded packets as martians when they
# arrive and leave by the same route. Loosen it rather than disable it.
sysctl -qw net.ipv4.conf.all.rp_filter=2 2>/dev/null || true
sysctl -qw "net.ipv4.conf.${LAN_IF}.rp_filter=2" 2>/dev/null || true

# Rewrite forwarded traffic to come from this machine, so replies return here
# rather than going straight back to the device and confusing it.
iptables -t nat -C POSTROUTING -o "${WAN_IF}" ! -s "${MY_IP}" -j MASQUERADE 2>/dev/null \
  || iptables -t nat -A POSTROUTING -o "${WAN_IF}" ! -s "${MY_IP}" -j MASQUERADE
iptables -C FORWARD -i "${LAN_IF}" -j ACCEPT 2>/dev/null \
  || iptables -I FORWARD 1 -i "${LAN_IF}" -j ACCEPT
iptables -C FORWARD -o "${LAN_IF}" -j ACCEPT 2>/dev/null \
  || iptables -I FORWARD 1 -o "${LAN_IF}" -j ACCEPT

echo "Forwarding and address translation are on."

if [[ -n "${SHAPE_MBIT}" ]]; then
  # Everything this gateway forwards leaves by this interface, in both
  # directions, so one shaper covers the whole of what it carries.
  tc qdisc del dev "${LAN_IF}" root 2>/dev/null || true
  tc qdisc add dev "${LAN_IF}" root handle 1: htb default 10
  tc class add dev "${LAN_IF}" parent 1: classid 1:10 htb \
      rate "${SHAPE_MBIT}mbit" ceil "${SHAPE_MBIT}mbit" quantum 1514
  tc qdisc add dev "${LAN_IF}" parent 1:10 handle 10: fq_codel
  echo "Shaping    : ${SHAPE_MBIT} Mbit/s, FQ-CoDel"
else
  echo "Shaping    : off"
fi

cat <<EOF

Now set this on the device you want behind the gateway
(Wi-Fi settings, IP set to static or manual):

    IP address  : an unused address on ${SUBNET:-this network}
                  e.g. ${MY_IP%.*}.200
    Subnet mask : 255.255.255.0
    Gateway     : ${MY_IP}      <-- this machine, not the router
    DNS         : 8.8.8.8

Then check the device still reaches the internet. If it does, its traffic is
passing through here. Confirm that from this machine with:

    sudo ./hw/gateway-check.sh

EOF
