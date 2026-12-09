"""Real recorded traffic for Model 1: labelled windows from the Encrypted VPN dataset.

Model 1 v1 learned only from simulation. On real recorded application traffic
in the laboratory it sorted traffic correctly 55% of the time, below the rules
(62%). This builds windows of real traffic, in the same 12 features and the
same row format as ``ml.sim_dataset``, so the next Model 1 can learn from both.

Source
------
Encrypted VPN dataset, Naas and Fesl, Data in Brief 51 (2023) 108945,
doi 10.1016/j.dib.2023.108945, Zenodo 7301756, licence CC BY 4.0. Each file is
one recording of one application (Google Meet, video streaming or web
browsing), made without a VPN and through each of six VPN protocols. Only
packet sizes, directions and times are used; there is no payload in it.

Labels and splits, chosen so that no recording is on two sides
--------------------------------------------------------------
The dataset labels whole recordings, not connections: a "streaming" recording
also holds thousands of small page and advertising connections. So:

* **Training, validation, calibration: the VPN recordings.** Through a VPN the
  application's traffic travels inside the tunnel. The tunnel is found as the
  recording's largest connection; every connection on the same protocol and
  server port lasting at least 30 s is a tunnel session (a recording may hold
  several), so labelling those by their recording is sound. Training
  uses OpenVPN, WireGuard and SSTP; validation L2TP; calibration L2TP over
  IPsec. PPTP's tunnel is GRE, not TCP or UDP, and is left out.
* **Test (``test_real``): the recordings made without a VPN**, a separate
  session of each application, labelled per connection by rules stated in
  advance: Meet's UDP connections lasting at least 10 s (the call's media);
  streaming connections that brought at least 5 MB down (the video); every
  browsing connection with at least 20 packets.

The laboratory's real-application scenario replays three connections from the
no-VPN recordings, so it too is a test on sessions Model 1 has never seen.

Features are built as the live observer builds them (1-second ticks, 2-second
windows), from the shared code in ``ml.experiments.header_second_opinion``.

Run from ``backend/`` (ijson streams the multi-gigabyte files)::

    pip install ijson==3.3.0
    python -m ml.real_dataset DATASET.zip ml/data/model1_real_v1.csv
"""

from __future__ import annotations

import argparse
import csv
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ml.experiments.header_second_opinion import MODEL_1_FEATURES, windows_from_ticks

APPS = {"meet": "INTERACTIVE", "streaming": "STREAMING_LIKE", "non_streaming": "WEB_VOICE"}
VPN_SPLITS = {
    "OpenVPN": "train",
    "WireGuard": "train",
    "SSTP": "train",
    "L2TP": "validation",
    "L2TP IPsec": "calibration",
}
TEST_SET = "Non VPN"
MIN_TUNNEL_SECONDS = 30
MAX_WINDOWS_PER_RECORDING = 2500
MEET_MIN_SECONDS = 10
STREAM_MIN_DOWN_BYTES = 5_000_000
WEB_MIN_PACKETS = 20
WEB_MAX_CONNECTIONS = 1500
COLUMNS = [
    "run_id", "split", "seed", "source", "tick_seconds", "flow_id", "elapsed_seconds",
    "shaping_active", "label", *MODEL_1_FEATURES,
]


@dataclass
class Connection:
    index: int
    protocol: str = ""
    port_src: int = 0
    port_dst: int = 0
    packets: int = 0
    down_bytes: int = 0
    first: float | None = None
    last: float = 0.0
    # second -> [down bytes, down packets, up bytes, up packets]
    ticks: dict[int, list[float]] = field(default_factory=dict)

    @property
    def seconds(self) -> float:
        return 0.0 if self.first is None else self.last - self.first

    @property
    def total_bytes(self) -> float:
        return sum(t[0] + t[2] for t in self.ticks.values())

    def windows(self) -> list[dict[str, float]]:
        if not self.ticks:
            return []
        start, end = min(self.ticks), max(self.ticks)
        rows: list[dict[str, float]] = []
        for upload in (False, True):
            b = 2 if upload else 0
            series = [self.ticks.get(s, [0.0, 0.0, 0.0, 0.0]) for s in range(start, end + 1)]
            tick_bytes = [t[b] for t in series]
            tick_packets = [int(t[b + 1]) for t in series]
            if sum(tick_packets) == 0:
                continue
            rows += windows_from_ticks(tick_bytes, tick_packets, upload, self.protocol == "udp")
        return rows


def read_connections(stream) -> list[Connection]:  # type: ignore[no-untyped-def]
    """Every connection in one recording, as per-second counts per direction.

    Event by event, so a tunnel with millions of packets is never held whole.
    The server is the end with the lower port; positive bytes were sent by the
    ``port_src`` end. A record covering several packets counts as that many.
    """
    import ijson  # only this step needs it

    out: list[Connection] = []
    conn: Connection | None = None
    size = count = 0
    stamp = ""
    for prefix, event, value in ijson.parse(stream):
        if prefix == "item" and event == "start_map":
            conn = Connection(index=len(out))
        elif conn is None:
            continue
        elif prefix == "item.ip_proto":
            conn.protocol = str(value)
        elif prefix == "item.port_src":
            conn.port_src = int(value)
        elif prefix == "item.port_dst":
            conn.port_dst = int(value)
        elif prefix == "item.x_packets.item.bytes":
            size = int(value)
        elif prefix == "item.x_packets.item.packets":
            count = max(1, int(value))
        elif prefix == "item.x_packets.item.timestamp_start":
            stamp = str(value)
        elif prefix == "item.x_packets.item" and event == "start_map":
            size, count, stamp = 0, 1, ""
        elif prefix == "item.x_packets.item" and event == "end_map":
            t = datetime.fromisoformat(stamp).timestamp()
            server_is_src = conn.port_src < conn.port_dst
            down = (size > 0) == server_is_src
            tick = conn.ticks.setdefault(int(t), [0.0, 0.0, 0.0, 0.0])
            k = 0 if down else 2
            tick[k] += abs(size)
            tick[k + 1] += count
            conn.packets += count
            if down:
                conn.down_bytes += abs(size)
            conn.first = t if conn.first is None else min(conn.first, t)
            conn.last = max(conn.last, t)
        elif prefix == "item" and event == "end_map":
            out.append(conn)
            conn = None
    return out


def select(app: str, vpn_set: str, conns: list[Connection]) -> list[Connection]:
    """The connections whose label is sound, by the rules in the module notes."""
    if vpn_set != TEST_SET:
        tunnels = [c for c in conns if c.protocol in ("tcp", "udp")]
        if not tunnels:
            return []
        top = max(tunnels, key=lambda c: c.total_bytes)
        port = min(top.port_src, top.port_dst)
        return [
            c for c in tunnels
            if c.protocol == top.protocol
            and min(c.port_src, c.port_dst) == port
            and c.seconds >= MIN_TUNNEL_SECONDS
        ]
    if app == "meet":
        return [c for c in conns if c.protocol == "udp" and c.seconds >= MEET_MIN_SECONDS]
    if app == "streaming":
        return [c for c in conns if c.down_bytes >= STREAM_MIN_DOWN_BYTES]
    web = [c for c in conns if c.protocol in ("tcp", "udp") and c.packets >= WEB_MIN_PACKETS]
    return web[:WEB_MAX_CONNECTIONS]


def _spread(rows: list, limit: int) -> list:  # type: ignore[type-arg]
    """At most ``limit`` rows, evenly across the recording."""
    if len(rows) <= limit:
        return rows
    step = len(rows) / limit
    return [rows[int(i * step)] for i in range(limit)]


def build(archive: Path, out: Path) -> None:
    sets = [*VPN_SPLITS, TEST_SET]
    with zipfile.ZipFile(archive) as z, out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for vpn_set in sets:
            split = VPN_SPLITS.get(vpn_set, "test_real")
            folder = vpn_set if vpn_set == TEST_SET else f"VPN/{vpn_set}"
            for app, label in APPS.items():
                member = f"encrypted_vpn_dataset/{folder}/{app}.json"
                with z.open(member) as stream:
                    chosen = select(app, vpn_set, read_connections(stream))
                written = 0
                labelled = [(conn, row) for conn in chosen for row in conn.windows()]
                if vpn_set != TEST_SET:
                    labelled = _spread(labelled, MAX_WINDOWS_PER_RECORDING)
                for conn, row in labelled:
                    run_id = f"real-{vpn_set.replace(' ', '_')}-{app}-{conn.index}"
                    writer.writerow(
                        {
                            "run_id": run_id,
                            "split": split,
                            "seed": 0,
                            "source": "REAL_TRACE",
                            "tick_seconds": 1.0,
                            "flow_id": f"{run_id}-{'up' if row['is_upload'] else 'down'}",
                            "elapsed_seconds": 2.0 * (row["window"] + 1),
                            "shaping_active": 0,
                            "label": label,
                            **{k: round(row[k], 4) for k in MODEL_1_FEATURES},
                        }
                    )
                    written += 1
                print(
                    f"{member}: {len(chosen)} connections "
                    + (
                        f"(tunnel {chosen[0].protocol} port "
                        f"{min(chosen[0].port_src, chosen[0].port_dst)}, "
                        f"{chosen[0].seconds:.0f} s) "
                        if chosen and vpn_set != TEST_SET
                        else ""
                    )
                    + f"-> {written} windows, split {split}",
                    flush=True,
                )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Model 1 windows from real recordings.")
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    build(args.archive, args.out)


if __name__ == "__main__":
    main()
