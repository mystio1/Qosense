import paramiko
import os
import time
import logging
from pathlib import Path
from urllib.request import urlopen
from urllib.error import URLError

import uvicorn
from sshtunnel import SSHTunnelForwarder


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("qosense-start")


def required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def wait_for_agent() -> None:
    health_url = "http://127.0.0.1:8100/health"

    for attempt in range(30):
        try:
            with urlopen(health_url, timeout=3) as response:
                if 200 <= response.status < 300:
                    logger.info("Azure QoSense agent health check passed.")
                    return
        except Exception:
            logger.info("Waiting for Azure agent... (%s/30)", attempt + 1)

        time.sleep(1)

    raise RuntimeError("Azure QoSense agent health check failed.")


def main() -> None:
    private_key = required_env("RENDER_SSH_PRIVATE_KEY")
    host_key = required_env("RENDER_SSH_KNOWN_HOSTS").strip()

    # Confirm the backend has its agent credentials.
    required_env("QOSENSE_LAB_AGENT_TOKEN")

    agent_url = os.getenv(
        "QOSENSE_LAB_AGENT_URL",
        "http://127.0.0.1:8100"
    ).rstrip("/")

    if agent_url != "http://127.0.0.1:8100":
        raise RuntimeError(
            "QOSENSE_LAB_AGENT_URL must be http://127.0.0.1:8100"
        )

    port = int(required_env("PORT"))

    # Write the private key securely inside the Render container.
    key_path = Path("/tmp/qosense_render_tunnel_key")
    key_text = private_key.replace("\\n", "\n").strip() + "\n"
    key_path.write_text(key_text, encoding="utf-8")
    key_path.chmod(0o600)

    tunnel = None

    try:
        logger.info("Connecting to Azure QoSense VM...")

        ssh_key = paramiko.Ed25519Key.from_private_key_file(
         str(key_path)
         )

        tunnel = SSHTunnelForwarder(
            ssh_address_or_host=("172.128.33.179", 22),
            ssh_username="azureuser",
            ssh_pkey=ssh_key,
            ssh_host_key=host_key,
            ssh_config_file=None,
            allow_agent=False,
            local_bind_address=("127.0.0.1", 8100),
            remote_bind_address=("127.0.0.1", 8100),
            set_keepalive=30.0,
            threaded=True,
        )

        tunnel.start()

        logger.info("SSH tunnel established successfully.")

        wait_for_agent()

        logger.info("Starting QoSense FastAPI backend...")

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

        key_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
