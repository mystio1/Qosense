# Real-link measurements

Every other measurement in this project comes from an emulated link: `netem`
inside network namespaces, at a rate and delay we chose. This page does not.
It was measured on a real connection, against real servers on the public
internet, with `hw/real_link_test.sh`.

It exists to answer one question: **does the queue this project targets form
outside the simulator, and does the same remedy remove it?**

The answer is yes, with a cost that is reported below rather than omitted.

---

## Method

A bulk download is run against several public sources over four parallel
connections, while `ping` measures round-trip time to `1.1.1.1`. Throughput is
read from the kernel's own interface counters, not from the downloader.

Three phases: idle, download with no shaping, and the same download with the
arrival rate held below what the link delivers, using HTB for the rate and
FQ-CoDel for the queue.

Three runs, 12 seconds per loaded phase. Figures below are medians of the
three. Round-trip time is reported at the 95th percentile, because the worst
moments are what break a call, not the average.

The laboratory agent is **not involved**. This is plain `tc` on the host's own
interface; `lab/` is untouched.

---

## Results

| | p95 RTT | added delay | throughput |
|---|---|---|---|
| Idle | 48.5 ms | — | — |
| Download, no shaping | 59.0 ms | **+8.9 ms** | 168.9 Mbps |
| Download, shaped | 50.1 ms | **+1.4 ms** | 64.0 Mbps |

Per-run p95 round-trip time, so the spread is visible:

| Run | idle | no shaping | shaped |
|---|---|---|---|
| 1 | 48.5 ms | 59.0 ms | 49.9 ms |
| 2 | 48.5 ms | 57.4 ms | 53.7 ms |
| 3 | 54.3 ms | 63.2 ms | 50.1 ms |

---

## What this shows

The standing queue is real and it appears outside the simulator. An unshaped
download added about **9 ms** to the 95th-percentile round-trip time; holding
the arrival rate below the link's delivery rate cut that to about **1.4 ms**.
That is the same mechanism the laboratory demonstrates, on a real path.

## What it costs, and why that matters

Throughput fell from 168.9 Mbps to 64.0 Mbps while shaped — a **62% loss**,
and far worse than the 85%-of-measured-rate the shaper was asked for. The
shaper did not reach its own target.

The cause is the environment, not the method. These runs were made inside
WSL2, where every packet is redirected through an intermediate functional
block device in software. Above roughly 60–70 Mbps that redirection becomes
the bottleneck. The laboratory does not show this because it runs at 100 Mbps
with a kernel built for it, and `sch_cake` — which does the same work in one
qdisc instead of two — is absent from the WSL2 kernel.

So the honest reading is: **the delay result is real, the throughput result is
an artefact of where it was measured.** A gateway doing this on hardware
intended for it would not pay anything like this cost. We have not measured
that, so we do not claim it.

## What this is not

- It is **one machine shaping its own traffic**, not QoSense acting as a
  gateway for a household. A device that does not cooperate can still spoil
  the link for everyone else on it.
- It uses the **fixed** mechanism, equivalent to the `FIXED_SHAPING` baseline.
  The adaptive controller, the capacity estimator and both models are not
  exercised here.
- The improvement is smaller than the laboratory's (+292.75 ms to +0.07 ms)
  because the laboratory deliberately emulates a badly buffered link. A real
  path that is already well provisioned has less to fix.
- Three runs on one connection on one day. Enough to show the effect exists,
  not enough to characterise it.

---

## Reproducing it

```bash
sudo ./hw/real_link_test.sh
```

See `hw/README.md` for options and for the data each run consumes. Results are
written to `hw/results/` and are deliberately not committed; the medians above
are what this project stands behind.
