# References

Work QoSense builds on or measures itself against. A reference marked *to confirm* was taken from a team research note and has not yet been checked against the source. Do not quote it in the deck or report until someone has checked it.

## Queue management and shaping

1. T. Høiland-Jørgensen, D. Täht and J. Morton. "Piece of CAKE: A Comprehensive Queue Management Solution for Home Gateways." IEEE LANMAN 2018. arXiv:1804.07617. It gives the reason QoSense shapes slightly below the bottleneck: so that the queue forms where we control it.
2. T. Høiland-Jørgensen, P. McKenney, D. Täht, J. Gettys and E. Dumazet. "The Flow Queue CoDel Packet Scheduler and Active Queue Management Algorithm." RFC 8290, January 2018. This is the FQ-CoDel (Fair Queuing with Controlled Delay) queue inside every QoSense class and in the fixed baseline.
3. K. Nichols and V. Jacobson. "Controlling Queue Delay." ACM Queue 10(5), 2012. This is CoDel, the delay-based queue management that FQ-CoDel builds on.
4. `tc-cake(8)`, Linux manual page, and the CAKE project wiki (bufferbloat.net). They cover the CAKE queue, which is planned as a benchmark arm.
5. `cake-autorate` (open source, GPL-2.0, the GNU General Public License). It adapts CAKE's rate from load and delay measurements. It is planned as an adaptive baseline and will be installed as an external tool, not copied into this repository.

## Measuring quality

6. B. I. Teigen Monclair, M. Olden and I. Kunze (Ed.). "Quality of Outcome (QoO)." RFC 10084, Informational, November 2026. QoSense uses its score in `backend/evaluation/qoo.py`, and the tests reproduce the RFC's worked example (Section 3.4).
7. R. Jain, D.-M. Chiu and W. Hawe. "A Quantitative Measure of Fairness and Discrimination for Resource Allocation in Shared Computer Systems." DEC Technical Report TR-301, 1984. QoSense uses Jain's fairness index between comparable flows (the video streams).
8. Flent, the FLExible Network Tester, and its RRUL (Realtime Response Under Load) tests, including `rrul46` for mixed IPv4 and IPv6. They are planned as an independent measurement.
9. `irtt`, the Isochronous Round-Trip Tester (GPL-3.0). It is planned for one-way delay.

## Machine learning

10. G. Ke, Q. Meng, T. Finley, T. Wang, W. Chen, W. Ma, Q. Ye and T.-Y. Liu. "LightGBM: A Highly Efficient Gradient Boosting Decision Tree." NeurIPS 2017. This is the algorithm behind both QoSense models.
11. C. Guo, G. Pleiss, Y. Sun and K. Q. Weinberger. "On Calibration of Modern Neural Networks." ICML 2017. It is the source of temperature scaling, which was tested for Model 1 and gave no gain (`docs/MODEL_1_REPORT.md`).
12. CESNET-QUIC22: a large dataset of encrypted QUIC traffic from backbone lines, from CESNET (Czech research network). It is published on Zenodo (record 7409924) with a paper in *Data in Brief*; *authors and year to confirm*. It is planned as a sanity check for Model 1.
13. A study of shortcut learning in encrypted-traffic classification ("Bias in the Shadows", arXiv:2601.10180) and the ShortcutCatcher tool (Politecnico di Torino). *Titles and authors to confirm.* They motivate the planned shortcut-learning check of Model 1.

## Congestion prediction (Model 2)

14. A machine-learning early-warning system for transport-layer bottlenecks, *Algorithms* (MDPI) 19(9), article 728, 2026. *Title and authors to confirm.* It keeps a strict time boundary between observation and prediction, as Model 2's labelling does.
15. A NIST (National Institute of Standards and Technology) study of congestion-collapse predictors. In it, a simple threshold predictor was the most accurate of five. *Title, authors and year to confirm.* This is why Model 2 had to beat a rule-based early warning, not just chance.
