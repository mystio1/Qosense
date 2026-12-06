"""Keep the computer awake while a long laboratory job runs.

On 6 December 2026 the laptop went to sleep in the middle of a soak test: the
controller's heartbeats stopped, the agent's watchdog rightly installed its
safe profile, and the run had to be thrown away. Long batches are exposed to
the same thing.

On Windows this asks the system not to sleep from idle until the job ends. It
cannot stop sleep when the lid is closed or the user chooses Sleep. On other
systems it does nothing; use ``systemd-inhibit`` there if needed.
"""

from __future__ import annotations

import contextlib
import ctypes
import sys
from collections.abc import Iterator

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


@contextlib.contextmanager
def keep_awake() -> Iterator[bool]:
    """Yields whether the request was accepted."""
    if sys.platform != "win32":
        yield False
        return
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.SetThreadExecutionState.restype = ctypes.c_uint
    kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint]
    accepted = kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) != 0
    try:
        yield accepted
    finally:
        kernel32.SetThreadExecutionState(ES_CONTINUOUS)
