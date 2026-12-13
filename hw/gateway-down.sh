#!/usr/bin/env bash
# Undo everything gateway-up.sh did, and leave the machine as it was.
#
#     sudo ./hw/gateway-down.sh
#
# Safe to run at any time, including when the gateway was never started.
# Remember to put the device's network settings back to automatic afterwards,
# or it will keep sending traffic to a gateway that is no longer forwarding.

set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Re-run with sudo." >&2
  exit 1
fi

WAN_IF="$(ip route show default | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')"
LAN_IF="${LAN_IF:-${WAN_IF}}"

if [[ -n "${LAN_IF}" ]]; then
  tc qdisc del dev "${LAN_IF}" root 2>/dev/null || true
  tc qdisc del dev "${LAN_IF}" ingress 2>/dev/null || true
fi

# Remove only the rules this tool adds, by matching them exactly.
MY_IP="$(ip -4 addr show "${LAN_IF}" 2>/dev/null | awk '/inet /{split($2,a,"/"); print a[1]; exit}')"
if [[ -n "${MY_IP}" && -n "${WAN_IF}" ]]; then
  while iptables -t nat -C POSTROUTING -o "${WAN_IF}" ! -s "${MY_IP}" -j MASQUERADE 2>/dev/null; do
    iptables -t nat -D POSTROUTING -o "${WAN_IF}" ! -s "${MY_IP}" -j MASQUERADE
  done
fi
while iptables -C FORWARD -i "${LAN_IF}" -j ACCEPT 2>/dev/null; do
  iptables -D FORWARD -i "${LAN_IF}" -j ACCEPT
done
while iptables -C FORWARD -o "${LAN_IF}" -j ACCEPT 2>/dev/null; do
  iptables -D FORWARD -o "${LAN_IF}" -j ACCEPT
done

sysctl -qw net.ipv4.ip_forward=0
sysctl -qw net.ipv4.conf.all.send_redirects=1
sysctl -qw "net.ipv4.conf.${LAN_IF}.send_redirects=1" 2>/dev/null || true
sysctl -qw net.ipv4.conf.all.rp_filter=1 2>/dev/null || true
sysctl -qw "net.ipv4.conf.${LAN_IF}.rp_filter=1" 2>/dev/null || true

echo "Gateway stopped: forwarding off, translation removed, shaping removed."
echo "Set the device's network settings back to automatic."
