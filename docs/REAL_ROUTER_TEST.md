# Real router test

> **Status: not yet run.** This page records the method and will hold the
> results once the test has actually been carried out. Nothing below the
> method line is a measurement yet, and no figures are claimed.

This is the one test where QoSense's mechanism stands between a **separate
physical device** and the internet, over a **real home router**. Everything in
`docs/HARDWARE_RESULTS.md` was a single machine shaping its own traffic; this
is a gateway with something behind it.

---

## What is being tested

Whether a device that is not generating the congestion is protected from it by
a gateway that is.

```
          Home router (Wi-Fi + internet)
           /                        \
     Ethernet                      Wi-Fi
         /                            \
    LAPTOP                          PHONE
 Ubuntu VM, bridged                streaming video
 gateway + FQ-CoDel          gateway set to the laptop
```

The phone joins the router's Wi-Fi normally, but its gateway is set by hand to
the laptop. Its traffic then travels phone → router → **laptop** → router →
internet. Every packet belonging to that phone is received and forwarded by
the laptop, so the laptop can shape it.

This is a *router on a stick*: traffic arrives and leaves by one interface.
Two things have to be disabled for it to work at all, and both are handled in
`hw/gateway-up.sh`:

- **ICMP redirects**, or the kernel tells the phone to skip the laptop and go
  straight to the router, quietly removing the gateway from the path.
- **Strict reverse path filtering**, or the forwarded packets are dropped as
  martians because they arrive and leave the same way.

## Why the usual shortcuts were not available

- The smart television has **no Ethernet port**, so it cannot be wired to the
  laptop.
- The laptop's built-in Intel Wi-Fi **cannot be passed through to the virtual
  machine**, because VirtualBox forwards USB devices and that card is on the
  PCIe bus. So the laptop cannot serve its own Wi-Fi without a USB adapter.
- **WSL2 cannot be the gateway.** Its address is on a private virtual network
  behind Windows that no other device can reach. The VirtualBox machine with a
  bridged adapter takes an address from the router directly, and can.

## Procedure

1. Laptop to router by Ethernet.
2. VirtualBox machine `rahul-ubu`, adapter set to **Bridged** on the Realtek
   Ethernet controller, so it takes an address from the router.
3. In the machine: `sudo ./hw/gateway-up.sh`
4. On the phone: Wi-Fi settings, IP set to static, **gateway set to the
   virtual machine's address**, DNS `8.8.8.8`.
5. `sudo ./hw/gateway-check.sh` — counts the packets actually forwarded and
   names their sources. **A device configured to use a gateway is not evidence
   that it does**; this is. The test does not proceed until it passes.
6. Phone plays video. Load is generated through the same gateway.
7. Measure the phone's experience unshaped, then with
   `sudo ./hw/gateway-up.sh --shape <rate>`.
8. `sudo ./hw/gateway-down.sh`, and set the phone back to automatic.

---

## Results

*Not yet recorded.*

When the test runs, this section will hold: the forwarded packet counts from
`gateway-check.sh`, the phone's round-trip time in each phase, whether the
video visibly stalled and recovered, the throughput given up, and how many
runs the figures came from — including any run where shaping did not help.

## What it will and will not show

Even when it passes, this is **one device behind a laptop**, not a household
behind a router appliance. The laptop is not a gateway product, the adaptive
controller and both models are not exercised, and the enforcement is plain
`tc` rather than the laboratory agent.

The claim it would support is: *a separate physical device, routed through our
gateway on a real home network, was protected from congestion it did not
cause.* Nothing wider than that.
