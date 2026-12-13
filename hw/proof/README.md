# Transcripts of real runs, kept as evidence.
# Committed on purpose: these are the record that a test actually happened.

## What is here

| File | What it is |
|---|---|
| `router-queue-comparison-*.log` | Written by the gateway itself: timestamp, kernel, routes, forwarding state, qdisc, and the run output |
| `01-gateway-forwarding.png` | The gateway's console: forwarding on, redirects off, packets forwarded for other devices |
| `02-queue-comparison-results.png` | The three runs, with both queue disciplines that were compared |
| `router-test-20261213.md` | Full session output, including what went wrong |
| `real-link-20261212.md` | The cellular runs, including the one that got worse when shaped |

The screenshots are captures of the virtual machine's own console, taken
through VirtualBox. They are a convenience: the logs and the scripts are the
evidence, because anyone can run them again and get their own.
