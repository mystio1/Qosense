# Real-link measurements

Every other measurement in this project comes from an emulated link: `netem`
inside network namespaces, at a rate and delay we chose. This page does not.
It was measured on a real cellular connection, against real servers on the
public internet, with `hw/real_link_test.sh`.

It answers one question: **does the standing queue this project targets form
outside the simulator, and does the same remedy remove it?**

---

## Setup

An iPhone on a mobile network, tethered to the test machine over USB. The
machine saturates the link in one direction while `ping` measures round-trip
time to `1.1.1.1`. Throughput is read from the kernel's own interface
counters, not from the transfer tool.

Three phases per run: idle, saturated with no shaping, and saturated with the
rate held at 85% of what the link was just measured to carry, using HTB for
the rate and FQ-CoDel for the queue.

Round-trip time is reported at the 95th percentile. The worst moments are what
break a call; the average hides them.

The laboratory agent is **not involved**. This is plain `tc` on the host's own
interface; nothing under `lab/` is touched.

---

## Upload is where the damage is

The first attempt saturated the **download** and barely moved anything: over
three runs the 95th percentile rose by a median of about 9 ms. A video call
does not notice 9 ms. The link is asymmetric — roughly 180 Mbps down against
15–30 Mbps up — and the downstream direction turned out to be well managed
already.

Saturating the **upload** was a different matter, adding roughly six times the
delay. The slower, more crudely buffered direction is where a call is actually
lost, and on this connection that is upstream. The script therefore defaults
to `DIRECTION=upload`.

Both results are given below, because the download result is the more
surprising one and omitting it would misrepresent the link.

---

## Results: upload saturated, 8 runs

Medians over 8 runs:

| | p95 RTT | added delay | throughput |
|---|---|---|---|
| Idle | 69.3 ms | — | — |
| Upload, no shaping | **125.5 ms** | **+56.2 ms** | 14.3 Mbps |
| Upload, shaped | **68.9 ms** | **-0.4 ms** | 10.7 Mbps |

Shaping returned the 95th percentile to its idle value while the upload
continued at about three quarters of its unshaped rate.

Every run, so the spread is visible rather than hidden behind a median:

| Run | idle p95 | no shaping | shaped | shaped better? |
|---|---|---|---|---|
| 1 | 48.0 ms | 114.0 ms | 69.4 ms | yes |
| 2 | 47.4 ms | 92.4 ms | **137.0 ms** | **no** |
| 3 | 51.2 ms | 148.0 ms | 47.3 ms | yes |
| 4 | 76.9 ms | 120.0 ms | 64.1 ms | yes |
| 5 | 82.1 ms | 121.0 ms | 68.3 ms | yes |
| 6 | 68.4 ms | 130.0 ms | 63.0 ms | yes |
| 7 | 70.1 ms | 148.0 ms | 95.8 ms | yes |
| 8 | 74.8 ms | 134.0 ms | 79.7 ms | yes |

**Seven runs of eight improved. Run 2 was worse when shaped**, by a wide
margin. The likely cause is that the shaped rate is derived from a probe taken
just beforehand, and on a mobile link the available rate moves underneath it:
shape to 85% of a rate that has since collapsed and the shaper is no longer
below the bottleneck, so it adds a queue instead of removing one. That failure
mode is precisely what an adaptive capacity estimator exists to prevent, and
this fixed-rate script has none. It is reported rather than dropped.

The link also degraded during the session — upload fell from about 30 Mbps in
the first three runs to about 13 Mbps in the last five, and idle round-trip
time rose from roughly 48 ms to roughly 75 ms. The effect held across both
conditions.

## Results: download saturated, 3 runs

| | p95 RTT | added delay | throughput |
|---|---|---|---|
| Idle | 48.5 ms | — | — |
| Download, no shaping | 59.0 ms | +8.9 ms | 168.9 Mbps |
| Download, shaped | 50.1 ms | +1.4 ms | 64.0 Mbps |

The delay improvement is real but small. The throughput cost is not: 62%,
far worse than the 85% target the shaper was given.

That cost is an artefact of the environment. These runs were made inside WSL2,
where inbound shaping redirects every packet through an intermediate device in
software, and above roughly 60–70 Mbps that redirection becomes the
bottleneck. Outbound shaping needs no such redirect, which is why the upload
figures do not show the same loss. `sch_cake`, which would do this work in one
qdisc instead of two, is absent from the WSL2 kernel. A gateway on hardware
intended for the job would not pay this. We have not measured that, so we do
not claim it.

---

## A video call was not disrupted

A second device on a video call, sharing the same connection, was unaffected
throughout — including the upload runs that added 56 ms to the 95th
percentile. The call was watched in every phase and never degraded.

That is consistent with the numbers. A loaded 95th percentile of 125 ms is
still within what a modern conferencing application hides with adaptive jitter
buffering and forward error correction; visible disruption needs several
hundred milliseconds, appreciable loss, or a worse-buffered link. The
laboratory's emulated link reaches 311 ms precisely because it is built to be
that bad.

**No claim is made here that QoSense rescued a call on real hardware.** What
was measured is the delay, and the delay is what is reported.

## What this is not

- It is **one machine shaping its own traffic**, not QoSense acting as a
  gateway for a household. A device that does not cooperate can still spoil
  the link for everyone else on it.
- It uses the **fixed** mechanism, equivalent to the `FIXED_SHAPING` baseline.
  The adaptive controller, the capacity estimator and both models are not
  exercised — and run 2 shows what their absence costs.
- The improvement is smaller than the laboratory's (+292.75 ms to +0.07 ms),
  which emulates a deliberately badly buffered link.
- One connection, one device, one session. Enough to show the effect is real
  outside the simulator; not enough to characterise it.

---

## Reproducing it

```bash
sudo ./hw/real_link_test.sh                  # upload, the default
DIRECTION=download sudo ./hw/real_link_test.sh
```

`hw/demo_live.sh` is the same thing paced for recording, with pauses between
phases. See `hw/README.md` for options and the data each run consumes.

Results are written to `hw/results/` and are deliberately not committed; the
tables above are what this project stands behind.
