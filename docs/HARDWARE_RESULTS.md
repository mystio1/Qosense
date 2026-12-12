# Real-link measurements

Every other measurement in this project comes from an emulated link: `netem`
inside network namespaces, at a rate and delay we chose. This page does not.
It was measured on a real cellular connection, against real servers on the
public internet, with `hw/real_link_test.sh`.

It answers one question: **does the standing queue this project targets form
outside the simulator, and does the same remedy remove it?**

It also answers a second question we did not set out to ask, and the answer
was no. That is recorded too.

---

## Setup

An iPhone on a mobile network, tethered to the test machine over USB, with its
hotspot shared to two more phones. The machine saturates the link while `ping`
measures round-trip time to `1.1.1.1`. Throughput is read from the kernel's
own interface counters, not from the transfer tool.

Three phases per run: idle, saturated with no shaping, and saturated with the
rate held below what the link was just measured to carry, using HTB for the
rate and FQ-CoDel for the queue.

Round-trip time is reported at the 95th percentile. The worst moments break a
call; the average hides them.

The laboratory agent is **not involved**. This is plain `tc` on the host's own
interface; nothing under `lab/` is touched.

---

## Saturating both directions is what hurts

Three load patterns were tried, and they differ by more than an order of
magnitude:

| Load | added delay (p95) | runs |
|---|---|---|
| Download only | +8.9 ms | 3 |
| Upload only | +56.2 ms | 8 |
| **Both at once** | **+179 to +185 ms** | 2 |

The link is asymmetric - roughly 180 Mbps down against 15-30 Mbps up - and
the downstream direction is already well managed, so loading it alone does
almost nothing. Loading the upload alone is six times worse.

Loading both together is worse than either, and worse than their sum. A
saturated uplink delays the acknowledgements the downlink depends on, so each
direction degrades the other. This is why the standard bufferbloat benchmark
loads both at once, and why testing one at a time understated the problem.

---

## Results: both directions saturated

Shaped to 70% of the rate measured moments earlier, in each direction:

| | idle p95 | saturated | shaped | up (Mbps) | down (Mbps) |
|---|---|---|---|---|---|
| Run A | 101.0 ms | **286.0 ms** | **76.2 ms** | 15.6 to 9.2 | 51.8 to 31.9 |
| Run B | 82.0 ms | **261.0 ms** | **76.8 ms** | 14.4 to 8.8 | 38.2 to 24.7 |

Saturation added about 180 ms to the 95th percentile. Shaping removed all of
it, finishing slightly **below** the idle figure in both runs - FQ-CoDel
manages the queue better than the interface's default discipline does, so the
shaped state is not merely as good as idle but marginally better.

Throughput cost: roughly 40% in each direction.

## Results: upload only, and what the safety margin is worth

The shaped rate is a percentage of a capacity probe taken seconds earlier. How
conservative that percentage is turns out to matter.

| | shaped to 85% | shaped to 70% |
|---|---|---|
| Runs | 8 | 6 |
| Idle p95 (median) | 69.3 ms | 90.7 ms |
| Saturated p95 (median) | 125.5 ms | 133.0 ms |
| Shaped p95 (median) | 68.9 ms | **64.8 ms** |
| Runs where shaping helped | **7 of 8** | **6 of 6** |
| Throughput while shaped | 10.7 Mbps | 9.2 Mbps |

At 85%, one run in eight was **worse** when shaped - 137.0 ms against 92.4 ms
unshaped. On a mobile link the available rate moves underneath the probe:
shape to 85% of a rate that has since collapsed and the shaper is no longer
below the bottleneck, so it adds a queue instead of removing one.

At 70% that did not happen in six runs, at a cost of about 14% more
throughput. The margin buys reliability and is paid for in capacity.

**This is the case for an adaptive capacity estimator, measured.** A fixed
percentage must either be wasteful or occasionally wrong, because it cannot
know the rate has changed. Estimating capacity continuously is the only way
out, and that is what QoSense's estimator does - though it was not used here.

Every upload run at 85%, so the spread is visible rather than hidden:

| Run | idle p95 | saturated | shaped | helped? |
|---|---|---|---|---|
| 1 | 48.0 ms | 114.0 ms | 69.4 ms | yes |
| 2 | 47.4 ms | 92.4 ms | **137.0 ms** | **no** |
| 3 | 51.2 ms | 148.0 ms | 47.3 ms | yes |
| 4 | 76.9 ms | 120.0 ms | 64.1 ms | yes |
| 5 | 82.1 ms | 121.0 ms | 68.3 ms | yes |
| 6 | 68.4 ms | 130.0 ms | 63.0 ms | yes |
| 7 | 70.1 ms | 148.0 ms | 95.8 ms | yes |
| 8 | 74.8 ms | 134.0 ms | 79.7 ms | yes |

The link degraded during that session - upload fell from about 30 Mbps to
about 13 Mbps and idle round-trip time rose from roughly 48 ms to 75 ms. The
effect held across both conditions.

---

## No application-level harm was observed, in any configuration

A second phone held a video call and a third streamed video, both sharing the
connection, while the tests ran. They were watched in every phase of every
configuration, including the bidirectional runs that reached **286 ms**.

**Neither was visibly affected at any point.** The call did not freeze,
pixelate or break up, and the stream did not stall or drop quality.

This is consistent with the numbers rather than in spite of them. 261-286 ms
round-trip is roughly 130-143 ms one way, and ITU-T G.114 puts the threshold
for acceptable interactive voice at 150 ms one way. The delay never crossed
the point at which a person notices, and modern conferencing codecs absorb
what is left with adaptive jitter buffering and forward error correction.

Breaking such a call visibly needs several hundred milliseconds more, or
appreciable packet loss. The emulated laboratory link reaches **311 ms of
added delay** - not 311 ms in total - precisely because it is built to be that
badly behaved. A well-provisioned 5G connection is not.

**No claim is made here that QoSense rescued a call on real hardware.** What
was measured is delay, and delay is what is reported. The honest summary is
that the problem is real and measurable on a real link, the remedy works, and
on this particular link neither was severe enough for a user to notice.

---

## What this is not

- It is **one machine shaping its own traffic**, not QoSense acting as a
  gateway for a household. The other devices shared the link but were never
  routed through the shaper, so they were never protected by it - only spared
  load the test machine stopped generating.
- It uses the **fixed** mechanism, equivalent to the `FIXED_SHAPING` baseline.
  The adaptive controller, the capacity estimator and both models are not
  exercised - and the 85% failure shows what their absence costs.
- Inbound shaping under WSL2 redirects every packet through an intermediate
  device in software, which becomes the bottleneck above roughly 60-70 Mbps.
  The download-only figures showed a 62% throughput loss for that reason.
  Outbound shaping needs no such redirect. A gateway on hardware intended for
  the job would not pay this; we have not measured that, so we do not claim
  it. `sch_cake`, which would replace both qdiscs with one, is absent from the
  WSL2 kernel.
- One connection, one device shaped, two sessions. Enough to show the effect
  is real outside the simulator; not enough to characterise it.

---

## Reproducing it

```bash
sudo ./hw/real_link_test.sh                        # upload, the default
DIRECTION=download sudo ./hw/real_link_test.sh
SHAPED_PERCENT=70 sudo ./hw/real_link_test.sh      # the wider margin
```

`hw/demo_live.sh` is the same thing paced for recording, with pauses between
phases. See `hw/README.md` for options and the data each run consumes.

Results are written to `hw/results/` and are deliberately not committed; the
tables above are what this project stands behind.
