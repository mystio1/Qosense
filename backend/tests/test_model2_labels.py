"""Model 2 onset labels: prediction, never detection.

Runs are written as strings, one character per tick:
``X`` qualifies (loaded delay and a full queue), ``.`` is quiet,
``d`` is loaded delay without saturation, ``s`` saturation without delay,
``u`` qualifies in the upload direction only, ``?`` has no measurement.
"""

from __future__ import annotations

import pytest

from ml.model2.labels import (
    LabelSpec,
    TickEvidence,
    find_episodes,
    label_run,
    label_windows,
    qualify,
)

SPEC = LabelSpec(persistence_ticks=3, refractory_ticks=4, horizon_ticks=(2, 5))


def _tick(char: str) -> TickEvidence:
    if char == "X":
        return TickEvidence(added_delay_ms=60.0, down_gateway_queue_percent=40.0)
    if char == "u":
        return TickEvidence(added_delay_ms=60.0, up_bottleneck_queue_percent=80.0)
    if char == "d":
        return TickEvidence(added_delay_ms=60.0, down_gateway_queue_percent=2.0)
    if char == "s":
        return TickEvidence(added_delay_ms=1.0, down_bottleneck_queue_percent=90.0)
    if char == "?":
        return TickEvidence(added_delay_ms=None)
    return TickEvidence(added_delay_ms=0.5, down_gateway_queue_percent=0.0)


def _run(pattern: str, spec: LabelSpec = SPEC):  # type: ignore[no-untyped-def]
    return label_run([_tick(c) for c in pattern], spec)


def _ys(labels) -> str:  # type: ignore[no-untyped-def]
    """One character per tick: 1, 0, or the first letter of the exclusion."""
    return "".join(
        str(w.y) if w.y is not None else (w.excluded or "?")[0] for w in labels
    )


class TestQualifying:
    def test_loaded_delay_without_saturation_does_not_qualify(self) -> None:
        assert not qualify(_tick("d"), SPEC).any

    def test_saturation_without_loaded_delay_does_not_qualify(self) -> None:
        # Users must feel the delay: a full queue alone is not the event.
        assert not qualify(_tick("s"), SPEC).any

    def test_delay_and_a_full_queue_qualify_in_that_direction(self) -> None:
        down = qualify(_tick("X"), SPEC)
        up = qualify(_tick("u"), SPEC)
        assert down.down and not down.up
        assert up.up and not up.down

    def test_a_missing_probe_never_qualifies_and_is_flagged(self) -> None:
        q = qualify(_tick("?"), SPEC)
        assert not q.any and q.missing


class TestEpisodes:
    def test_the_onset_is_the_first_qualifying_tick_not_the_confirmation(self) -> None:
        _, episodes, _ = _run("......XXXXXX.........")
        (episode,) = episodes
        assert episode.onset == 6
        assert episode.confirmed == 8  # onset + P - 1, never the event time
        assert episode.end == 11

    def test_a_single_spike_is_never_an_episode(self) -> None:
        _, episodes, _ = _run("....X......X.X.......")
        assert episodes == []

    def test_a_blip_does_not_block_real_congestion_right_after_it(self) -> None:
        _, episodes, _ = _run("...X..XXXXX..........")
        assert [e.onset for e in episodes] == [6]

    def test_a_short_gap_does_not_split_an_episode(self) -> None:
        _, episodes, _ = _run("..XXXX..XXXX..........")  # gap 2 < R=4
        assert [(e.onset, e.end) for e in episodes] == [(2, 11)]

    def test_a_long_gap_starts_a_new_episode(self) -> None:
        _, episodes, _ = _run("..XXXX.....XXXX.........")  # gap 5 >= R=4
        assert [e.onset for e in episodes] == [2, 11]

    def test_the_direction_is_whichever_qualified_at_the_onset(self) -> None:
        _, episodes, _ = _run("....uuuuu.........")
        assert episodes[0].direction == "up"


class TestWindows:
    def test_windows_before_the_onset_are_positive_up_to_the_horizon(self) -> None:
        _, _, labels = _run("..........XXXXX............")
        # H=2: ticks 8 and 9 precede onset 10 within the horizon.
        assert _ys(labels[2])[6:12] == "0011ii"

    def test_every_window_from_the_onset_is_excluded_even_before_confirmation(self) -> None:
        _, episodes, labels = _run("..........XXXXX............")
        onset, end = episodes[0].onset, episodes[0].end
        for horizon_labels in labels.values():
            for t in range(onset, end + 1):
                assert horizon_labels[t].y is None
                assert horizon_labels[t].excluded == "in_episode"

    def test_a_blip_leaves_its_neighbours_labelled_negative(self) -> None:
        _, _, labels = _run("......X.X..................")
        assert set(_ys(labels[2])[:15]) == {"0"}

    def test_the_end_of_the_recording_is_censored_not_negative(self) -> None:
        _, _, labels = _run(".........................")
        tail = _ys(labels[5])
        # The last H + P - 1 ticks cannot know whether an onset would be confirmed.
        assert tail.endswith("c" * (5 + SPEC.persistence_ticks - 1))
        assert "c" not in tail[: len(tail) - 7]

    def test_a_missing_measurement_is_excluded_not_labelled(self) -> None:
        _, _, labels = _run("....?...........")
        assert labels[2][4].excluded == "missing"

    def test_a_longer_horizon_has_more_positives(self) -> None:
        _, _, labels = _run("..............XXXX..........")
        assert _ys(labels[5]).count("1") == 5
        assert _ys(labels[2]).count("1") == 2


class TestSpec:
    def test_every_threshold_is_part_of_the_dataset_key(self) -> None:
        base = LabelSpec()
        for change in (
            {"delay_threshold_ms": 15.0},
            {"utilisation_threshold": 0.85},
            {"queue_threshold_percent": 10.0},
            {"persistence_ticks": 5},
            {"refractory_ticks": 20},
            {"horizon_ticks": (3,)},
        ):
            assert LabelSpec(**change).key() != base.key()  # type: ignore[arg-type]

    @pytest.mark.parametrize(
        "bad", [{"persistence_ticks": 0}, {"refractory_ticks": 0}, {"horizon_ticks": ()}]
    )
    def test_nonsensical_specs_are_refused(self, bad) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ValueError):
            LabelSpec(**bad)


def test_label_windows_works_per_horizon_from_given_episodes() -> None:
    qualified = [qualify(_tick(c), SPEC) for c in "......XXXX......"]
    episodes = find_episodes(qualified, SPEC)
    assert [w.y for w in label_windows(qualified, episodes, 1, SPEC)][4:6] == [0, 1]
