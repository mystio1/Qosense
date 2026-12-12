# Real-link test

Everything else in this repository measures an emulated link: `netem` inside
network namespaces, with a rate and a delay we chose. This directory does not.
It runs on a real connection, against real servers, and measures what actually
happens.

It is deliberately kept apart from `lab/`. It touches no namespace, no `qos-`
interface and nothing the laboratory agent owns, so it cannot disturb the
deployed system.

---

## What it demonstrates

A bulk download fills a queue somewhere in the operator's equipment. Every
other packet then waits behind it, so a call or a game becomes unusable. The
fix is to hold the arrival rate slightly **below** what the link can deliver,
so the queue forms where a fair queue can keep it short.

That is the mechanism the whole project rests on. This test shows it on a real
link rather than a simulated one.

---

## Setup

```
                 Internet
                    |
              Phone A (mobile data)
             /                    \
     USB cable                  hotspot
          |                     /      \
      LAPTOP                Phone B   Phone C
  (big download)          (video call) (video)
```

Phone A provides the connection and shares it two ways: by USB cable to the
laptop, and by hotspot to the other phones. All four devices contend for the
same cellular link.

The laptop is the heavy downloader. When it limits itself, the queue drains and
**the other devices benefit** — that is the point being demonstrated.

---

## Running it

On the laptop, in Linux (WSL2 or a virtual machine), with Phone A tethered:

```bash
sudo ./hw/real_link_test.sh
```

It writes a dated report into `hw/results/`.

Options:

```bash
DURATION=60 sudo ./hw/real_link_test.sh          # longer phases, steadier numbers
RATE_MBIT=8 sudo ./hw/real_link_test.sh          # fix the shaped rate yourself
PING_TARGET=8.8.8.8 sudo ./hw/real_link_test.sh  # different target
```

**Run it three to five times.** A cellular link varies minute to minute, so a
single run proves little. Report the median and say how many runs it came from.

### Mobile data

Each run downloads for roughly `PROBE_SECONDS + 2 × DURATION` seconds. At
20 Mbps and the default 30-second phases that is about **175 MB per run**, so
five runs is close to **1 GB**. Check your allowance before starting, and lower
`DURATION` if that is too much.

---

## A video call did not break, and that is worth recording too

The obvious demonstration is a second device on a video call that falls apart
when the link is saturated and recovers when it is shaped. **We tried it and
the call did not break.** It was unaffected throughout, in both directions,
including the upload runs that added 56 ms to the 95th percentile.

That is not a failure of the measurement. 125 ms of round-trip time is still
inside what a modern conferencing application absorbs: adaptive jitter buffers
and forward error correction are built precisely to hide this much. Breaking
one visibly needs several hundred milliseconds, heavy loss, or a far more
crudely buffered link than this one.

So the evidence here is the **measured delay**, not an anecdote about a call.
Do not claim a call was rescued. If it is ever reproduced on a worse link, the
observation can be added then, with the conditions it needed.

If you do attempt it, keep the terminal in frame beside the device so the two
are visibly connected, and report what actually happened either way.

---

## What this does not show

Say this plainly wherever the results are quoted:

- It is **one machine shaping its own traffic**, not QoSense acting as a
  gateway for the household. A device that does not cooperate can still spoil
  the link for everyone.
- The laboratory agent (`lab/agent`) is **not involved**. The enforcement here
  is plain `tc`: HTB for the rate, FQ-CoDel for the queue. That is the same
  mechanism as the project's `FIXED_SHAPING` baseline, not the adaptive
  controller.
- The link is mobile data, which varies far more than fixed broadband. Expect
  noisier numbers than the laboratory's.

The honest claim is: *the problem and the fix were both reproduced outside the
simulator, on real hardware over a real connection.* Nothing more than that.

---

## If CAKE is unavailable

The WSL2 kernel ships no `sch_cake`, so this script uses HTB plus FQ-CoDel,
which is present everywhere. If you run it somewhere with CAKE available, a
single `cake bandwidth Nmbit` qdisc would replace both and behave slightly
better. The conclusion does not change.
