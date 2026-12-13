# Transcript: real router test, 13 December 2026

Raw output from the session behind `docs/REAL_ROUTER_TEST.md`. Commands were
run on the gateway over SSH, so this is a copy of what the terminal returned
rather than a file the machine wrote itself. The figures here are the ones the
results page quotes; nothing has been reordered or left out, including the
runs that went against us.

Gateway: Ubuntu virtual machine, bridged onto the router's network.
Device behind it: a phone at `192.168.0.200`, gateway set by hand to the
virtual machine.

---

## 1. The gateway, as configured

```
interface: enp0s3
addresses:
enp0s3           UP             192.168.0.114/24 metric 100 192.168.0.131/24
ip_forward=1 redirects=0
-A POSTROUTING -j MASQUERADE
DNS OK
idle rtt:
rtt min/avg/max/mdev = 4.226/5.048/6.253/0.726 ms
```

`redirects=0` matters: left on, the kernel tells the phone to reach the router
directly and the gateway drops silently out of the path.

## 2. The phone really was behind it

Counters either side of a ten second window, with the phone in use:

```
Chain FORWARD (policy ACCEPT 755 packets, 269K bytes)      before
Chain FORWARD (policy ACCEPT 889 packets, 337K bytes)      after
```

Live capture during that window:

```
10:47:07.682335 IP 103.243.115.105.443 > 192.168.0.200.60873: tcp 1428
10:47:07.696496 IP 192.168.0.200.60873 > 103.243.115.105.443: tcp 0
10:47:07.753163 IP 192.168.0.200.60871 > 35.190.118.8.443: tcp 0
10:47:07.757359 IP 192.168.0.200.60866 > 57.144.177.32.443: tcp 0
```

And again at the end of the measurement runs, while they were still going:

```
Chain FORWARD (policy ACCEPT 91541 packets, 56M bytes)     before the runs
Chain FORWARD (policy ACCEPT 120K packets, 74M bytes)      after the runs

11:01:31.772398 IP 103.249.241.201.443 > 192.168.0.200.50600: UDP, length 1250
11:01:31.775919 IP 192.168.0.200.50600 > 103.249.241.201.443: UDP, length 58
11:01:31.778082 IP 103.249.241.201.443 > 192.168.0.200.50600: UDP, length 1250
11:01:31.781901 IP 192.168.0.200.50600 > 103.249.241.201.443: UDP, length 58
```

## 3. The link on its own showed nothing to fix

Shaping the real uplink at 70% of measured rate, three runs:

```
RUN 1 | idle=14.4ms | unshaped=10.1ms (26Mbps) | shaped=14.1ms (17Mbps, cap 18)
RUN 2 | idle=5.7ms  | unshaped=13.3ms (28Mbps) | shaped=8.8ms  (18Mbps, cap 19)
RUN 3 | idle=10.5ms | unshaped=9.1ms  (27Mbps) | shaped=16.4ms (17Mbps, cap 18)
```

No consistent effect; in two runs the loaded figure was below idle. The
virtual machine was not the limit — the Windows host measured 23.6 Mbit/s
upload on the same router against the machine's 26 to 28, so the real uplink
was genuinely saturated and simply did not build a queue worth removing.

## 4. Queue discipline at a bottleneck, which is the real question

Gateway shaped to 5 Mbit/s. Six upload streams. The only difference between
the two conditions is the queue beneath the same HTB class.

First pass, three runs at a 15 Mbit/s bottleneck — the effect is there but
small, because at that rate the buffer barely fills:

```
RUN 1 | idle=13.1ms | big-FIFO=32.9ms | FQ-CoDel=7.2ms
RUN 2 | idle=13.9ms | big-FIFO=20.0ms | FQ-CoDel=16.8ms
RUN 3 | idle=4.7ms  | big-FIFO=26.1ms | FQ-CoDel=6.2ms
```

Second pass, five runs at 5 Mbit/s, which is what the results page quotes:

```
RUN 1 | idle=5.0 | pfifo=71.4 | fq_codel=8.4
RUN 2 | idle=5.4 | pfifo=74.5 | fq_codel=15.1
RUN 3 | idle=6.2 | pfifo=77.4 | fq_codel=14.2
RUN 4 | idle=5.2 | pfifo=78.0 | fq_codel=19.7
RUN 5 | idle=4.7 | pfifo=75.7 | fq_codel=8.2
```

Medians: idle 5.2 ms, deep FIFO 75.7 ms, FQ-CoDel 14.2 ms. FQ-CoDel improved
the worst case in all five.

## 5. Things that went wrong, kept for the record

- The virtual machine's emulated adapter (`82540EM`) caps receive throughput
  at well under 1 Mbit/s, against 61 Mbit/s on the host over the same link, so
  no download measurement was possible through it. Upload was unaffected.
- Switching the adapter to `virtio` to fix that left the machine unable to
  boot its network, and it was reverted.
- After the reboot the machine took a different lease, `192.168.0.114`, which
  orphaned the phone's gateway setting. `192.168.0.131` was added back as a
  second address rather than reconfiguring the phone.
- `systemd-resolved` stopped resolving names after the bridge change;
  `/etc/resolv.conf` was pointed straight at `8.8.8.8`.
- No application-level harm was ever observed. The phone streamed video
  throughout, in both conditions, and never visibly stalled.
