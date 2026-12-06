"""The laboratory client reuses one connection instead of opening one per request.

A LIVE run makes several agent requests a second for as long as it runs.
Opening a fresh TCP connection for each left thousands of sockets in
TIME_WAIT and once exhausted the local ports on Windows mid-batch, losing a
watchdog heartbeat. This test runs a real local HTTP server and counts the
client ports the requests arrive from.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from app.lab.client import LabAgentClient


class _Recorder(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive
    ports: list[int] = []

    def _reply(self) -> None:
        type(self).ports.append(self.client_address[1])
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        body = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _reply
    do_POST = _reply

    def log_message(self, *args: Any) -> None:  # keep test output quiet
        return


@pytest.fixture
def server():  # type: ignore[no-untyped-def]
    _Recorder.ports = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_sequential_requests_share_one_connection(server: str) -> None:
    client = LabAgentClient(server, "token")
    try:
        for _ in range(10):
            client.get_metrics()
            client.heartbeat()
    finally:
        client.close()
    assert len(_Recorder.ports) == 20
    connections = len(set(_Recorder.ports))
    assert connections == 1, f"{connections} connections for 20 requests"


def test_a_closed_client_can_be_closed_again(server: str) -> None:
    client = LabAgentClient(server, "token")
    client.close()
    client.close()
