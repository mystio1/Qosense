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

## Capturing the part that matters

The script measures the laptop. The stronger evidence is on **Phone B**, the
device that is not downloading anything and still suffers.

Record this, in one continuous video if you can:

1. Start a video call on Phone B. Let it settle — it should be clear.
2. Start the unshaped download on the laptop. **The call breaks up.**
3. Apply shaping. **The call recovers while the download continues.**

A judge watching a call come back is more persuasive than any table. Keep the
laptop's terminal in frame so the two are visibly connected.

For numbers from Phone B, run a continuous ping to the same target from a
terminal app and screenshot it in each of the three states.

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
