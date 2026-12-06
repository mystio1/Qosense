"""Which controller code a set of measurements was taken with.

A results file records a hash of every controller source file at the moment
its batch *started*. The report compares those hashes with the code as it is
now and names every file that differs. A file-time comparison is not enough:
code changed while a long batch is running is newer than the batch's start
but older than its results file, and would go unnoticed.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

# Everything that decides what the controller measures, believes or does.
CONTROLLER_SOURCES = [
    "app/config.py",  # defaults such as hold time and step limits
    "app/control",
    "app/lab",
    "app/models",
    "app/runtime/experiment.py",
    "app/simulation/engine.py",
]


def _files() -> list[Path]:
    files: list[Path] = []
    for entry in CONTROLLER_SOURCES:
        path = BACKEND / entry
        files.extend([path] if path.is_file() else sorted(path.glob("*.py")))
    return files


def controller_fingerprint() -> dict[str, str]:
    """SHA-256 of each controller source file, line endings normalised."""
    out: dict[str, str] = {}
    for path in _files():
        content = path.read_bytes().replace(b"\r\n", b"\n")
        out[path.relative_to(BACKEND).as_posix()] = hashlib.sha256(content).hexdigest()
    return out


def changed_since(recorded: dict[str, str]) -> list[str]:
    """Controller files added, removed or edited since ``recorded`` was taken."""
    current = controller_fingerprint()
    return sorted(
        name
        for name in set(current) | set(recorded)
        if current.get(name) != recorded.get(name)
    )
