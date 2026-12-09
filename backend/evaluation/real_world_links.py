"""Link profiles taken from public, real-world measurements.

Each profile sets only the emulated provider link (download rate, upload rate
and base round-trip time). The household traffic, the controller and every
result are still ours, measured in our laboratory. A profile records where
each number came from, so a reader can check it, and any departure from the
source (for example a laboratory minimum) is stated in ``adjustments``.

Measurement Lab (M-Lab) Network Diagnostic Tool (NDT) data are released under
the Creative Commons Zero (CC0 1.0) waiver.
"""

from __future__ import annotations

from typing import Any

MLAB_SOURCE = {
    "dataset": "Measurement Lab (M-Lab) NDT monthly statistics, downloads_by_country and "
    "uploads_by_country",
    "period": "October 2026 (2026-10-01 to 2026-11-01, UTC)",
    "country": "India (IN)",
    "download_tests": 27_788_841,
    "upload_tests": 17_437_514,
    "licence": "CC0 1.0 Universal (no rights reserved)",
    "url": "https://www.measurementlab.net/data/monthly-stats",
    # The citation M-Lab asks for on the dataset page.
    "citation": "The M-Lab Monthly Stats, 2009-01-01-present. "
    "https://measurementlab.net/data/monthly-stats/",
    "files": [
        "https://storage.googleapis.com/mlab-sandbox-iqb-us-central1/cache/v1/"
        "20261001T000000Z/20261101T000000Z/downloads_by_country/data.parquet",
        "https://storage.googleapis.com/mlab-sandbox-iqb-us-central1/cache/v1/"
        "20261001T000000Z/20261101T000000Z/uploads_by_country/data.parquet",
    ],
    "caveats": [
        "NDT tests are run by anyone who opens a speed test, on any access "
        "network, so the figures mix home broadband with mobile connections.",
        "NDT latency is the minimum round-trip time seen during the test, used "
        "here as the link's base round-trip time.",
        "The provider's buffer size is not published; the laboratory default "
        "(900 packets) is kept.",
    ],
}

FCC_SOURCE = {
    "dataset": "FCC Measuring Broadband America, Thirteenth Fixed Broadband Report "
    "(2023), Chart 2 (advertised rates) and Chart 7 (latency under load by ISP)",
    "period": "September-October 2022 test data, weekday peak hours 19:00-23:00",
    "country": "United States",
    "licence": "United States Government work (public domain, 17 U.S.C. 105)",
    "url": "https://data.fcc.gov/download/measuring-broadband-america/2023/",
    "files": [
        "https://data.fcc.gov/download/measuring-broadband-america/2023/Chart02-fixed-2023.xlsx",
        "https://data.fcc.gov/download/measuring-broadband-america/2023/Chart07-fixed-2023.xlsx",
    ],
    "caveats": [
        "The rates are the FCC's weighted average advertised DSL rates; its panel "
        "measured sustained speeds close to advertised.",
        "The FCC ended its fixed-broadband measurement partnership in August 2023, "
        "so 2022 is the most recent published panel.",
        "US homes, not Indian ones: this profile calibrates the laboratory's "
        "bufferbloat against a large, audited measurement programme.",
    ],
}

LINK_PROFILES: dict[str, dict[str, Any]] = {
    "india_median": {
        "label": "Typical Indian connection (M-Lab median, Oct 2026)",
        "parameters": {
            "bottleneck_download_mbps": 30.2,
            "bottleneck_upload_mbps": 8.2,
            "base_rtt_ms": 26.6,
        },
        "source_values": {
            "download_p50_mbps": 30.1638,
            "upload_p50_mbps": 8.1812,
            "latency_p50_ms": 26.59,
        },
        "adjustments": [],
        "source": MLAB_SOURCE,
    },
    "us_dsl_fcc": {
        "label": "US DSL home (FCC Measuring Broadband America, 2022)",
        "parameters": {
            "bottleneck_download_mbps": 30.6,
            "bottleneck_upload_mbps": 9.5,
            "base_rtt_ms": 25.5,
            "queue_limit_packets": 198.0,
        },
        "source_values": {
            "download_advertised_dsl_2022_mbps": 30.57,
            "upload_advertised_dsl_2022_mbps": 9.46,
            # Median over the four DSL ISPs of Chart 7's idle latency.
            "latency_idle_dsl_median_ms": 25.51,
            # Median over the same ISPs of (latency under download load - idle).
            "latency_added_under_download_load_dsl_median_ms": 77.535,
        },
        "derived": [
            "Provider buffer: 198 packets of 1500 bytes, which at 30.57 Mbps holds "
            "77.5 ms, the median extra delay the FCC measured on DSL while a "
            "download ran. A full buffer therefore adds what real DSL homes saw."
        ],
        "adjustments": [],
        "source": FCC_SOURCE,
    },
    "india_lower_quartile": {
        "label": "Slower Indian connection (M-Lab lower quarter, Oct 2026)",
        "parameters": {
            "bottleneck_download_mbps": 8.3,
            "bottleneck_upload_mbps": 2.0,
            "base_rtt_ms": 45.2,
        },
        "source_values": {
            "download_p25_mbps": 8.2701,
            "upload_p25_mbps": 0.6262,
            # M-Lab orders its latency percentiles from worst to best:
            # latency_p25 is the value a quarter of tests were worse than.
            "latency_p25_ms": 45.228,
        },
        "adjustments": [
            "Upload raised from 0.63 to 2.0 Mbps, the laboratory's minimum: the "
            "scenario's video call alone sends 1.6 Mbps upward, so 0.63 Mbps "
            "could not carry it under any policy."
        ],
        "source": MLAB_SOURCE,
    },
}


def link_profile(name: str) -> dict[str, Any]:
    """A named profile; unknown names are refused rather than guessed."""
    try:
        return LINK_PROFILES[name]
    except KeyError:
        raise ValueError(
            f"Unknown link profile {name!r}; choose one of {', '.join(LINK_PROFILES)}"
        ) from None
