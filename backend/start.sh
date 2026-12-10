#!/usr/bin/env bash
set -Eeuo pipefail

: "${RENDER_SSH_PRIVATE_KEY:?Missing SSH private key}"
: "${RENDER_SSH_KNOWN_HOSTS:?Missing SSH host key}"
: "${PORT:?Missing Render port}"

mkdir -p "$HOME/.ssh"

printf '%s\n' "$RENDER_SSH_PRIVATE_KEY" > "$HOME/.ssh/id_ed25519"
printf '%s\n' "$RENDER_SSH_KNOWN_HOSTS" > "$HOME/.ssh/known_hosts"

chmod 700 "$HOME/.ssh"
chmod 600 "$HOME/.ssh/id_ed25519" "$HOME/.ssh/known_hosts"

ssh -i "$HOME/.ssh/id_ed25519" \
  -o IdentitiesOnly=yes \
  -o StrictHostKeyChecking=yes \
  -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=30 \
  -o ServerAliveCountMax=3 \
  -N -L 127.0.0.1:8100:127.0.0.1:8100 \
  azureuser@172.128.33.179 &

TUNNEL_PID=$!

cleanup() {
  kill "$TUNNEL_PID" 2>/dev/null || true
  if [[ -n "${APP_PID:-}" ]]; then
    kill "$APP_PID" 2>/dev/null || true
  fi
}

trap cleanup EXIT INT TERM

for attempt in {1..20}; do
  if curl --silent --fail http://127.0.0.1:8100/health >/dev/null; then
    echo "QoSense lab tunnel connected"
    break
  fi

  if ! kill -0 "$TUNNEL_PID" 2>/dev/null; then
    echo "SSH tunnel failed" >&2
    exit 1
  fi

  sleep 1
done

curl --silent --fail http://127.0.0.1:8100/health >/dev/null

echo "QoSense lab tunnel connected"

uvicorn app.main:app --host 0.0.0.0 --port "$PORT" &
APP_PID=$!

wait "$APP_PID"
