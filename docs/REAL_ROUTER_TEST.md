# Real router test

This is the one test where the mechanism stands between a **separate physical
device** and the internet, over a **real home router**. Everything in
`docs/HARDWARE_RESULTS.md` was a single machine shaping its own traffic. Here a
phone is routed through a gateway, and the gateway decides what its queue does.

---

## Setup

```
          Home router, fibre (192.168.0.1)
           /                          \
     Ethernet                        Wi-Fi
         /                              \
  Ubuntu VM, bridged                   PHONE
  192.168.0.131                   192.168.0.200
  gateway + tc                  gateway set to .131
```

The phone joins the router's Wi-Fi normally, but its gateway is set by hand to
the virtual machine. Its traffic then travels phone → router → **gateway** →
router → internet, and every packet of it is received and forwarded by the
gateway.

This is a *router on a stick*: traffic arrives and leaves by one interface.
Two kernel behaviours have to be changed or it silently fails — ICMP redirects,
which would tell the phone to bypass the gateway, and strict reverse path
filtering, which would drop the forwarded packets as martians.

## Evidence the phone was actually behind the gateway

Configuring a device to use a gateway is not evidence that it does. These are:

```
Chain FORWARD (policy ACCEPT 91541 packets, 56M bytes)     before the runs
Chain FORWARD (policy ACCEPT 120K packets, 74M bytes)      after the runs
```

Roughly 29,000 packets were forwarded during the test. A live capture taken at
the end, while the runs were still in progress:

```
IP 103.249.241.201.443 > 192.168.0.200.50600: UDP, length 1250
IP 192.168.0.200.50600 > 103.249.241.201.443: UDP, length 58
```

That is the phone's own video traffic, being carried by the gateway.

---

## What was measured, and why it is framed this way

The fibre link itself showed **no bufferbloat worth fixing**. Saturating its
upload at about 25 Mbit/s moved the 95th percentile by a few milliseconds and
the direction of the change was inconsistent across three runs. There was
nothing on that link for shaping to improve, and that is reported rather than
hidden.

So the question became the one the project actually turns on: **given a
bottleneck, does the queue discipline at that bottleneck matter?**

The gateway was therefore set to shape at 5 Mbit/s — below what the link
delivers, which is what a Quality of Service gateway does — and the **only
variable changed between the two conditions was the queue discipline at that
bottleneck**:

| | Queue at the bottleneck | Represents |
|---|---|---|
| A | `pfifo limit 1000` | a deep dumb buffer, as a cheap router ships |
| B | `fq_codel` | what this project installs |

Same rate, same six upload streams, same phone, same minute. Round-trip time
is measured by `ping` to `1.1.1.1` at the 95th percentile.

## Results, 5 runs

| Run | idle | deep FIFO | FQ-CoDel |
|---|---|---|---|
| 1 | 5.0 ms | 71.4 ms | 8.4 ms |
| 2 | 5.4 ms | 74.5 ms | 15.1 ms |
| 3 | 6.2 ms | 77.4 ms | 14.2 ms |
| 4 | 5.2 ms | 78.0 ms | 19.7 ms |
| 5 | 4.7 ms | 75.7 ms | 8.2 ms |
| **median** | **5.2 ms** | **75.7 ms** | **14.2 ms** |

**FQ-CoDel improved the worst-case delay in all five runs**, by a median factor
of 5.3. The deep FIFO figures are remarkably tight — 71.4 to 78.0 ms — because
a full buffer drains at a fixed rate, which is exactly the behaviour the
project exists to remove.

FQ-CoDel does not quite reach the idle figure (14.2 ms against 5.2 ms). It is
not meant to: it keeps a queue short, it does not abolish it.

---

## What this shows

A real phone, on a real home network, routed through this gateway, had its
worst-case delay cut from 75.7 ms to 14.2 ms by changing nothing except the
queue discipline the gateway applied to it.

## What this does not show

- **The bottleneck was created by the gateway**, not by the internet
  connection. The fibre link did not congest on its own at 25 Mbit/s. Shaping
  below the line rate is what a Quality of Service gateway does, but the
  congestion here is one this gateway chose to create in order to manage it.
- **Round-trip time was measured from the gateway, not from the phone.** The
  phone's traffic crosses the same bottleneck and the same queue, so the figure
  stands for what the phone experienced, but it was not measured on the handset.
- **No application-level harm was observed.** The phone was streaming video
  throughout and it did not visibly stall in either condition. 75 ms is not
  enough to disturb a modern player. See the same finding in
  `docs/HARDWARE_RESULTS.md`.
- **One device, one gateway, one evening.** This is a laptop acting as a
  gateway, not a router appliance, and the adaptive controller, the capacity
  estimator and both models were not exercised. Enforcement was plain `tc`.
- Download could not be tested. The virtual machine's emulated network adapter
  caps receive throughput at well under 1 Mbit/s, far below the 61 Mbit/s the
  host reaches on the same link, so no honest download measurement was
  available through it.

---

## Reproducing it

On a machine bridged onto the router's network:

```bash
sudo ./hw/gateway-up.sh            # forwarding, NAT, redirect and rp_filter fixes
sudo ./hw/gateway-check.sh         # refuses to pass unless packets are really forwarded
sudo ./hw/gateway-down.sh          # undo, then set the device back to automatic
```

Point the device's gateway at the machine's address, then compare
`pfifo limit 1000` against `fq_codel` beneath an HTB class at the same rate.
