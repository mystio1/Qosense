"""Download-rate traces from a public, real-world 4G dataset.

A copy of ``lab/agent/traces.py`` so the backend can describe the scenarios
without importing laboratory code; ``tests/test_real_world_traces.py`` checks
the two copies are identical.

Source: D. Raca, J. J. Quinlan, A. H. Zahran and C. J. Sreenan, "Beyond
Throughput: a 4G LTE Dataset with Channel and Context Metrics", ACM Multimedia
Systems Conference (MMSys) 2018. Dataset DOI 10.5281/zenodo.1219679, file
``LTE_Dataset.zip``, licensed under Creative Commons Attribution 4.0
(CC BY 4.0). Two Irish mobile operators, one sample per second.

Changes made here (as CC BY 4.0 asks us to indicate): only the ``DL_bitrate``
column is used, converted from kbit/s to Mbit/s. From each trace the first
10 s are skipped (start-up), the next 120 s are kept, and each pair of
seconds is averaged into one 2 s step. Location, cell and signal columns are
not copied. The selection rule, fixed before any run: of the 15 ``static``
traces, keep those whose median download is at least 20 Mbps (enough for this
household at all); of those four, take the two whose medians are closest to
the group's middle (42.0 and 42.1 Mbps), one from each operator.

The traces record the rate a phone achieved, which can sit below what the
network could have carried; they are replayed as the provider's link rate, as
trace-driven emulators commonly do.
"""

from __future__ import annotations

TRACE_STEP_SECONDS = 2.0

# static/A_2017.12.18_12.20.34.csv, seconds 10-129: operator A, steady.
UCC_4G_STEADY_MBPS: tuple[float, ...] = (
    41.8, 40.2, 42.3, 41.1, 41.6, 42.0, 42.2, 42.1, 41.8, 40.5,
    42.1, 42.1, 42.6, 41.7, 42.1, 42.6, 37.9, 43.7, 42.0, 42.2,
    42.1, 42.1, 42.1, 41.8, 42.0, 42.0, 39.9, 45.5, 42.3, 42.2,
    41.9, 42.1, 42.0, 42.3, 42.0, 41.9, 42.3, 41.2, 42.0, 42.0,
    41.5, 41.9, 37.1, 43.1, 42.1, 42.1, 41.6, 42.3, 42.1, 42.3,
    42.0, 42.1, 41.9, 40.3, 41.8, 42.1, 41.8, 42.0, 42.1, 40.2,
)

# static/B_2018.02.12_16.14.01.csv, seconds 10-129: operator B, fluctuating.
UCC_4G_VARIABLE_MBPS: tuple[float, ...] = (
    19.9, 16.6, 12.5, 32.5, 29.4, 15.9, 17.5, 22.8, 33.9, 45.1,
    31.1, 32.6, 36.7, 35.9, 24.1, 11.4, 9.2, 14.3, 23.4, 29.9,
    22.1, 22.4, 30.9, 38.2, 28.8, 26.7, 32.6, 20.5, 18.4, 19.3,
    21.4, 24.9, 30.1, 26.5, 27.9, 19.8, 34.8, 40.6, 47.1, 32.7,
    31.0, 64.1, 61.8, 57.8, 47.1, 38.4, 31.7, 28.1, 48.3, 50.8,
    56.6, 65.8, 62.9, 48.2, 34.9, 42.1, 39.7, 32.6, 32.8, 34.4,
)

# Served with the results, so the page can name its source.
TRACE_SOURCE = {
    "dataset": "Beyond Throughput: a 4G LTE Dataset with Channel and Context Metrics",
    "authors": "D. Raca, J. J. Quinlan, A. H. Zahran, C. J. Sreenan (University College Cork)",
    "venue": "ACM Multimedia Systems Conference (MMSys) 2018",
    "doi": "10.5281/zenodo.1219679",
    "url": "https://doi.org/10.5281/zenodo.1219679",
    "licence": "CC BY 4.0",
    "traces": {
        "real_4g_steady": "static/A_2017.12.18_12.20.34.csv, seconds 10-129 (operator A)",
        "real_4g_variable": "static/B_2018.02.12_16.14.01.csv, seconds 10-129 (operator B)",
    },
    "caveats": [
        "The traces record the rate a phone achieved, which can sit below what the "
        "network could carry; they are replayed as the link rate, as trace-driven "
        "emulators commonly do.",
        "Only the download rate is replayed; upload (20 Mbps) and base round-trip "
        "time (18 ms) stay at the laboratory default.",
        "Measured in Ireland in 2017-2018 on 4G phones, not on Indian home broadband.",
    ],
}


# Real application connections replayed packet by packet in the laboratory's
# ``real_app_traffic`` scenario. The packet files live with the laboratory
# agent (lab/agent/packet_traces); only their source is needed here.
PACKET_TRACE_SOURCE = {
    "dataset": "Encrypted VPN traffic dataset (Non VPN part)",
    "authors": "M. Naas, J. Fesl (University of South Bohemia)",
    "venue": "Data in Brief 46 (2023) 108945, doi:10.1016/j.dib.2023.108945",
    "doi": "10.5281/zenodo.7301756",
    "url": "https://doi.org/10.5281/zenodo.7301756",
    "licence": "CC BY 4.0",
    "traces": {
        "call-down / call-up": (
            "meet.json flow 34: Google Meet call, UDP to relay port 3478, 124 s "
            "(0.36 Mbps down, 0.012 Mbps up)"
        ),
        "tv1-stream": (
            "streaming.json flow 3447: largest streaming connection, QUIC video, 88 s, "
            "looped (3.41 Mbps down on average, in bursts)"
        ),
        "web-phone": (
            "non_streaming.json: the 218 web connections of the median 120 s window, "
            "merged (2.43 Mbps down on average, in bursts)"
        ),
    },
    "caveats": [
        "Open-loop replay: packets keep their recorded sizes, order and gaps whatever "
        "the network does, so the result shows how the gateway treats these real "
        "patterns, not how the applications would have adapted.",
        "Bursts recorded on a faster link are stretched so the replay never sends "
        "faster than the emulated link's rate.",
        "All replayed packets are datagrams, including the browsing trace's TCP "
        "connections. The game stays synthetic: the dataset has no game traffic.",
    ],
}
