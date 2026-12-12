"""Start the QoSense backend on Render.

The privileged laboratory agent runs on the Azure host and binds to loopback
there, so it is never exposed to the internet. This process reaches it over an
SSH tunnel: Render's own ``127.0.0.1:8100`` is forwarded to ``127.0.0.1:8100``
on Azure.

The tunnel is supervised on a background thread rather than built once at
startup. The web service therefore starts and stays up whether or not Azure is
reachable. While the laboratory host is stopped the site keeps serving and
reports the laboratory as unreachable; when the host comes back the tunnel is
rebuilt automatically, with no redeploy. The backend re-checks agent health
every few seconds, so LIVE mode returns on its own.
"""

import base64
import logging
import os
import socket
import threading
import time
from pathlib import Path
from urllib.request import urlopen

import paramiko
import uvicorn
from sshtunnel import SSHTunnelForwarder

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s:%(name)s:%(message)s",
)

logger = logging.getLogger("qosense-start")

# The laboratory host. Overridable so a changed Azure address is a
# configuration change on Render, never a code change here.
AZURE_HOST = os.getenv("QOSENSE_AZURE_HOST", "172.128.33.179")
AZURE_USER = os.getenv("QOSENSE_AZURE_USER", "azureuser")
AZURE_SSH_PORT = int(os.getenv("QOSENSE_AZURE_SSH_PORT", "22"))

LOCAL_AGENT_HOST = "127.0.0.1"
LOCAL_AGENT_PORT = 8100

SECRET_KEY_PATH = Path("/etc/secrets/render_tunnel_key")

# Supervisor timings.
PROBE_INTERVAL_SECONDS = 10.0
RECONNECT_BACKOFF_MIN_SECONDS = 5.0
RECONNECT_BACKOFF_MAX_SECONDS = 60.0
# Rebuild the tunnel after this many consecutive probe failures, even when the
# SSH transport still claims to be active: a transport can go stale when the
# far host disappears without closing the connection.
PROBE_FAILURES_BEFORE_REBUILD = 3
TCP_PRECHECK_TIMEOUT_SECONDS = 5.0


def required_env(name: str) -> str:
    value = os.environ.get(name)

    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")

    return value


def load_azure_host_key() -> paramiko.Ed25519Key:
    """Load the Azure SSH public host key.

    Supports both formats:
    ssh-ed25519 AAAA... root@qosense
    [172.128.33.179]:22 ssh-ed25519 AAAA...
    """

    host_key_line = required_env("RENDER_SSH_KNOWN_HOSTS").strip()

    parts = host_key_line.split()

    try:
        key_index = parts.index("ssh-ed25519")
    except ValueError as exc:
        raise RuntimeError(
            "RENDER_SSH_KNOWN_HOSTS does not contain an ssh-ed25519 host key. "
            "Check the Azure /etc/ssh/ssh_host_ed25519_key.pub output."
        ) from exc

    if key_index + 1 >= len(parts):
        raise RuntimeError("Azure SSH host key is incomplete.")

    try:
        key_data = base64.b64decode(parts[key_index + 1], validate=True)
        host_key = paramiko.Ed25519Key(data=key_data)
    except Exception as exc:
        raise RuntimeError(
            "Could not parse Azure SSH host key. Check RENDER_SSH_KNOWN_HOSTS."
        ) from exc

    logger.info("Azure SSH host key loaded successfully.")
    return host_key


def azure_ssh_reachable() -> bool:
    """Cheap test that the Azure host is accepting SSH connections.

    A deallocated virtual machine does not refuse connections, it drops them,
    so a full SSH handshake against one can hang for minutes. This bounded
    check keeps the supervisor responsive.
    """

    try:
        with socket.create_connection(
            (AZURE_HOST, AZURE_SSH_PORT),
            timeout=TCP_PRECHECK_TIMEOUT_SECONDS,
        ):
            return True
    except OSError:
        return False


def agent_healthy() -> bool:
    """Whether the laboratory agent answers through the tunnel."""

    health_url = f"http://{LOCAL_AGENT_HOST}:{LOCAL_AGENT_PORT}/health"

    try:
        with urlopen(health_url, timeout=5) as response:
            return 200 <= response.status < 300
    except Exception:
        return False


def build_tunnel(
    ssh_key: paramiko.PKey,
    host_key: paramiko.PKey,
) -> SSHTunnelForwarder:
    tunnel = SSHTunnelForwarder(
        ssh_address_or_host=(AZURE_HOST, AZURE_SSH_PORT),
        ssh_username=AZURE_USER,
        ssh_pkey=ssh_key,
        ssh_host_key=host_key,
        ssh_config_file=None,
        allow_agent=False,
        local_bind_address=(LOCAL_AGENT_HOST, LOCAL_AGENT_PORT),
        remote_bind_address=("127.0.0.1", 8100),
        set_keepalive=30.0,
        threaded=True,
    )
    tunnel.daemon_forward_servers = True
    tunnel.daemon_transport = True
    tunnel.start()
    return tunnel


def close_tunnel(tunnel: SSHTunnelForwarder | None) -> None:
    """Stop a tunnel, releasing the local port so it can be rebound."""

    if tunnel is None:
        return

    try:
        tunnel.stop()
    except Exception:
        logger.warning("Ignoring an error while closing the previous tunnel.")


def supervise_tunnel(
    ssh_key: paramiko.PKey,
    host_key: paramiko.PKey,
) -> None:
    """Keep the SSH tunnel to Azure open for the lifetime of the process.

    Runs forever on a daemon thread. Never raises: a failure here must leave
    the web service running and serving, not bring it down.
    """

    tunnel: SSHTunnelForwarder | None = None
    backoff = RECONNECT_BACKOFF_MIN_SECONDS
    consecutive_probe_failures = 0
    announced_down = False

    while True:
        try:
            transport_active = tunnel is not None and tunnel.is_active

            if transport_active and agent_healthy():
                if announced_down:
                    logger.info("Azure laboratory is reachable again.")
                    announced_down = False
                consecutive_probe_failures = 0
                backoff = RECONNECT_BACKOFF_MIN_SECONDS
                time.sleep(PROBE_INTERVAL_SECONDS)
                continue

            if transport_active:
                # The tunnel is up but nothing answered. Give the agent a
                # moment to come back before tearing the tunnel down: it
                # restarts on its own after a crash.
                consecutive_probe_failures += 1
                if consecutive_probe_failures < PROBE_FAILURES_BEFORE_REBUILD:
                    logger.info(
                        "Laboratory agent did not answer (%s/%s); waiting.",
                        consecutive_probe_failures,
                        PROBE_FAILURES_BEFORE_REBUILD,
                    )
                    time.sleep(PROBE_INTERVAL_SECONDS)
                    continue
                logger.info("Laboratory agent still silent; rebuilding the tunnel.")

            close_tunnel(tunnel)
            tunnel = None
            consecutive_probe_failures = 0

            if not azure_ssh_reachable():
                if not announced_down:
                    logger.info(
                        "Azure host %s is not accepting SSH yet; "
                        "the site stays up and will reconnect on its own.",
                        AZURE_HOST,
                    )
                    announced_down = True
                time.sleep(backoff)
                backoff = min(backoff * 2, RECONNECT_BACKOFF_MAX_SECONDS)
                continue

            logger.info("Connecting to the Azure laboratory host...")
            tunnel = build_tunnel(ssh_key, host_key)
            logger.info("SSH tunnel established successfully.")

        except Exception as exc:
            # Log the class and message, never the key material or token.
            logger.warning(
                "Tunnel supervisor could not connect (%s: %s); retrying in %.0fs.",
                type(exc).__name__,
                exc,
                backoff,
            )
            close_tunnel(tunnel)
            tunnel = None
            announced_down = True
            time.sleep(backoff)
            backoff = min(backoff * 2, RECONNECT_BACKOFF_MAX_SECONDS)


def main() -> None:
    # Validate required application configuration before binding anything.
    required_env("QOSENSE_LAB_AGENT_TOKEN")

    agent_url = os.getenv(
        "QOSENSE_LAB_AGENT_URL",
        "http://127.0.0.1:8100",
    ).rstrip("/")

    if agent_url != "http://127.0.0.1:8100":
        raise RuntimeError("QOSENSE_LAB_AGENT_URL must be http://127.0.0.1:8100")

    port = int(required_env("PORT"))

    # Configuration errors are raised here, at startup, because they can only
    # be fixed by changing the service's configuration. Azure being offline is
    # not a configuration error and must not stop the site from serving.
    host_key = load_azure_host_key()

    if not SECRET_KEY_PATH.is_file():
        raise RuntimeError(
            "Azure SSH private key not found at /etc/secrets/render_tunnel_key"
        )

    logger.info("Loading Azure SSH private key...")
    ssh_key = paramiko.Ed25519Key.from_private_key_file(str(SECRET_KEY_PATH))

    supervisor = threading.Thread(
        target=supervise_tunnel,
        args=(ssh_key, host_key),
        name="azure-tunnel-supervisor",
        daemon=True,
    )
    supervisor.start()

    logger.info("Starting QoSense FastAPI backend...")
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
