class TestRateArrivingAcrossTheLinkIsAFloor:
    """Download traffic that reached the gateway crossed the link: capacity is at least that."""

    @staticmethod
    def _overloaded(arrived: bool, seconds: int = 90) -> list[CapacityEstimate]:
        # An 8.3 Mbps link, its provider queue kept full by traffic that does
        # not slow down: about 1.6 s of delay whatever this gateway shapes to.
        est = CapacityEstimator(Settings(), Direction.DOWNLOAD)
        _feed(est, 0.0, served_mbps=8.3, offered_mbps=8.3, queue_occupancy_percent=0.0,
              added_delay_ms=1600.0, shaped_total_mbps=None)
        out = []
        for t in range(1, seconds):
            shaped = est.current(now=T0 + timedelta(seconds=t)).usable_capacity_mbps or 8.3
            served = min(shaped, 8.3) * 0.98
            out.append(
                _feed(est, float(t), served_mbps=served, offered_mbps=8.3,
                      queue_occupancy_percent=0.0, added_delay_ms=1600.0,
                      shaped_total_mbps=shaped, arrived_mbps=8.3 if arrived else None)
            )
        return out

    def test_without_the_floor_the_estimate_falls_far_below_the_link(self) -> None:
        # What the LIVE run on 7 December 2026 showed (2.1 Mbps on 8.3).
        lowest = min(e.usable_capacity_mbps or 0.0 for e in self._overloaded(arrived=False))
        assert lowest < 0.75 * 8.3

    def test_with_the_floor_it_never_drops_below_what_arrived(self) -> None:
        history = self._overloaded(arrived=True)
        # Usable capacity is the estimate less the headroom that keeps shaping
        # just below the link.
        headroom = Settings().capacity_headroom_fraction
        assert min(e.usable_capacity_mbps or 0.0 for e in history[3:]) >= 8.3 * headroom - 1e-3
        assert any(e.reason == "RAISED_TO_RATE_ARRIVING_ACROSS_THE_LINK" for e in history)
        assert history[-1].quality is not DataQuality.STALE

    def test_the_floor_does_not_stop_shaping_below_a_responsive_link(self) -> None:
        # 30 Mbps link with traffic that backs off: arrivals follow our shaped
        # rate, so the floor never holds the estimate above the link.
        est = CapacityEstimator(Settings(), Direction.DOWNLOAD)
        _feed(est, 0.0, served_mbps=60.0, offered_mbps=60.0, queue_occupancy_percent=0.0,
              added_delay_ms=20.0, shaped_total_mbps=None)
        for t in range(1, 60):
            shaped = est.current(now=T0 + timedelta(seconds=t)).usable_capacity_mbps or 60.0
            delivered = min(shaped, 30.0) * 0.98
            _feed(est, float(t), served_mbps=delivered, offered_mbps=delivered,
                  queue_occupancy_percent=0.0,
                  added_delay_ms=40.0 if shaped > 30.0 else 1.0,
                  shaped_total_mbps=shaped, arrived_mbps=delivered)
        final = est.current(now=T0 + timedelta(seconds=60)).usable_capacity_mbps or 0.0
        assert final <= 31.0, final

    def test_no_floor_without_an_estimate(self) -> None:
        # A trickle arriving says nothing about the ceiling; no estimate is invented.
        est = CapacityEstimator(Settings(), Direction.DOWNLOAD)
        e = _feed(est, 0.0, served_mbps=0.5, offered_mbps=0.5, queue_occupancy_percent=0.0,
                  added_delay_ms=0.5, shaped_total_mbps=None, arrived_mbps=0.5)
        assert e.usable_capacity_mbps is None
