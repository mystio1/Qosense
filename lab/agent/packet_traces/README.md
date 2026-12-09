# Real application packet traces

These files hold the packet timing, size and direction of real recorded
connections. The laboratory replays them in the `real_app_traffic` scenario
(see `agent/replay.py`). They contain no packet contents: the source dataset
kept only sizes and times, and the replay sends zeros.

Source: Naas, M. and Fesl, J., "A novel dataset for encrypted virtual private
network traffic analysis", Data in Brief 46 (2023) 108945,
doi:10.1016/j.dib.2023.108945. Data: doi:10.5281/zenodo.7301756.
Licence: Creative Commons Attribution 4.0 (CC BY 4.0). Changed as described
below.

Only the "Non VPN" part is used, so each trace is the application itself, not
a tunnel.

| Trace | From | What it is | Down / up (average) |
|---|---|---|---|
| `meet_call` | `Non VPN/meet.json`, flow 34 | Google Meet call over UDP to the media relay port 3478, the whole 124 s connection | 0.36 / 0.012 Mbps |
| `quic_stream` | `Non VPN/streaming.json`, flow 3447 | The largest streaming connection by downstream bytes: QUIC (UDP 443) video, 88 s, looped to fill a run | 3.41 / 0.02 Mbps |
| `web_browse` | `Non VPN/non_streaming.json`, window 130 | All 218 web connections (server port 443 or 80) that start in the 120 s window with the median downstream volume, merged | 2.43 / 0.07 Mbps |

## How they were made

Each file is `{"trace_id", "source", "duration_seconds", "packets"}`. Each
packet is `[seconds from the first packet, bytes, "D" or "U"]`.

- **Direction.** In the dataset a positive size was sent by the `port_src`
  end and a negative one by the `port_dst` end. (Checked on HTTPS
  connections: the large packets come from port 443.) The server is the end
  with the lower port, and what it sent is downstream (`D`).
- **Size.** The dataset's size is the IP packet length. A record covering
  several packets is split into that many equal packets.
- **Fixed selection rules.** Tunnel (GRE) flows were excluded because they
  carry several applications and their direction cannot be told from ports.
  - Call: the one Meet media connection.
  - Stream: the largest connection.
  - Browsing: the capture was cut into consecutive 120 s windows, and the
    window with the median downstream volume was chosen. Its quartiles were
    1.84, 2.43 and 2.95 Mbps.

## Limits

- The replay is open-loop. Packets keep their recorded order and gaps
  whatever the network does, so a replay shows how the gateway treats this
  real pattern, not how the application would have adapted.
- The recording was made on a faster link. The replay therefore stretches
  bursts so it never sends faster than the emulated link's rate.
- Packets larger than the link's 1500-byte limit are capture artefacts: the
  network card merged several packets into one. They are split back into
  1500-byte packets.
- The replay carries everything as datagrams, including the browsing trace's
  TCP connections.
- The dataset has no game traffic, so the game in `real_app_traffic` stays
  synthetic.
