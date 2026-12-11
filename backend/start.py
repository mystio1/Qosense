
import base64
import logging
import os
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

AZURE_HOST = "172.128.33.179"
AZURE_USER = "azureuser"
AZURE_SSH_PORT = 22

LOCAL_AGENT_HOST = "127.0.0.1"
LOCAL_AGENT_PORT = 8100

SECRET_KEY_PATH = Path("/etc/secrets/render_tunnel_key")


def required_env(name: str) -> str:
    value = os.environ.get(name)

    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}"
        )

    return value


def load_azure_host_key() -> paramiko.Ed25519Key:
    """
    Load the Azure SSH public host key.

    Supports both formats:
    ssh-ed25519 AAAA... root@qosense
    [172.128.33.179]:22 ssh-ed25519 AAAA...
    """

    host_key_line = required_env(
        "RENDER_SSH_KNOWN_HOSTS"
    ).strip()

    parts = host_key_line.split()

    try:
        key_index = parts.index("ssh-ed25519")
    except ValueError as exc:
        raise RuntimeError(
            "RENDER_SSH_KNOWN_HOSTS does not contain "
            "an ssh-ed25519 host key. Check the Azure "
            "/etc/ssh/ssh_host_ed25519_key.pub output."
        ) from exc

    if key_index + 1 >= len(parts):
        raise RuntimeError(
            "Azure SSH host key is incomplete."
        )

    try:
        key_data = base64.b64decode(
            parts[key_index + 1],
            validate=True,
        )

        host_key = paramiko.Ed25519Key(
            data=key_data
        )

        logger.info(
            "Azure SSH host key loaded successfully."
        )

        return host_key

    except Exception as exc:
        raise RuntimeError(
            "Could not parse Azure SSH host key. "
            "Check RENDER_SSH_KNOWN_HOSTS."
        ) from exc


def wait_for_agent() -> None:
    health_url = (
        f"http://{LOCAL_AGENT_HOST}:{LOCAL_AGENT_PORT}/health"
    )

    for attempt in range(1, 31):
        try:
            with urlopen(health_url, timeout=3) as response:
                if 200 <= response.status < 300:
                    logger.info(
                        "Azure QoSense agent health check passed."
                    )
                    return

        except Exception:
            logger.info(
                "Waiting for Azure agent (%s/30)...",
                attempt,
            )

        time.sleep(1)

    raise RuntimeError(
        "Azure QoSense agent health check failed. "
        "Check whether the agent is running on Azure."
    )


def main() -> None:
    # Validate required application configuration.
    required_env("QOSENSE_LAB_AGENT_TOKEN")

    agent_url = os.getenv(
        "QOSENSE_LAB_AGENT_URL",
        "http://127.0.0.1:8100",
    ).rstrip("/")

    if agent_url != "http://127.0.0.1:8100":
        raise RuntimeError(
            "QOSENSE_LAB_AGENT_URL must be "
            "http://127.0.0.1:8100"
        )

    port = int(required_env("PORT"))

    # Load and validate Azure SSH host key.
    host_key = load_azure_host_key()

    # Check Render Secret File.
    if not SECRET_KEY_PATH.is_file():
        raise RuntimeError(
            "Azure SSH private key not found at "
            "/etc/secrets/render_tunnel_key"
        )

    tunnel = None

    try:
        logger.info("Loading Azure SSH private key...")

        ssh_key = paramiko.Ed25519Key.from_private_key_file(
            str(SECRET_KEY_PATH)
        )

        logger.info("Connecting to Azure QoSense VM...")

        tunnel = SSHTunnelForwarder(
            ssh_address_or_host=(
                AZURE_HOST,
                AZURE_SSH_PORT,
            ),
            ssh_username=AZURE_USER,
            ssh_pkey=ssh_key,
            ssh_host_key=host_key,
            ssh_config_file=None,
            allow_agent=False,
            local_bind_address=(
                LOCAL_AGENT_HOST,
                LOCAL_AGENT_PORT,
            ),
            remote_bind_address=(
                "127.0.0.1",
                8100,
            ),
            set_keepalive=30.0,
            threaded=True,
        )

        tunnel.start()

        logger.info(
            "SSH tunnel established successfully."
        )

        # Verify Azure lab agent connectivity.
        wait_for_agent()

        logger.info(
            "Starting QoSense FastAPI backend..."
        )

        uvicorn.run(
            "app.main:app",
            host="0.0.0.0",
            port=port,
            log_level="info",
        )

    finally:
        if tunnel is not None:
            tunnel.stop()
            logger.info("SSH tunnel stopped.")


if __name__ == "__main__":
    main()
