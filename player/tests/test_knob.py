import pytest

from pocketplayer.input.knob import COUNTS, Accelerator, KnobDecoder, wrap_delta

STEP = COUNTS / 24  # ~170.7 counts per click


def turn(dec, start, total, steps=40):
    """Rotate from `start` by `total` counts in small polls; return clicks."""
    clicks = 0
    for i in range(1, steps + 1):
        clicks += dec.feed(int(round(start + total * i / steps)) % COUNTS)
    return clicks


@pytest.mark.parametrize("new,old,expected", [
    (10, 5, 5),
    (5, 10, -5),
    (2, 4090, 8),        # crossing zero clockwise
    (4090, 2, -8),       # crossing zero counter-clockwise
    (2048, 0, -2048),    # exactly half a turn is ambiguous: treated as backwards
    (0, 0, 0),
])
def test_wrap_delta(new, old, expected):
    assert wrap_delta(new, old) == expected


def test_first_reading_only_anchors():
    dec = KnobDecoder()
    assert dec.feed(1234) == 0


def test_full_turn_gives_24_clicks_each_way():
    dec = KnobDecoder()
    dec.feed(100)
    assert turn(dec, 100, COUNTS) == 24
    assert turn(dec, 100, -COUNTS) == -24


def test_turn_across_zero_is_continuous():
    dec = KnobDecoder()
    start = 4000
    dec.feed(start)
    assert turn(dec, start, 5 * STEP) == 5


def test_jitter_at_boundary_does_not_chatter():
    dec = KnobDecoder(hysteresis=0.25)
    dec.feed(0)
    # sit right on the half-way boundary between detents and wobble
    edge = int(0.5 * STEP)
    total = 0
    for i in range(200):
        total += dec.feed(edge + (6 if i % 2 else -6))
    assert total == 0


def test_hysteresis_requires_extra_travel():
    dec = KnobDecoder(hysteresis=0.25)
    dec.feed(0)
    assert dec.feed(int(0.7 * STEP)) == 0      # past half, not past 0.75
    assert dec.feed(int(0.8 * STEP)) == 1
    # coming back a little does not undo the click
    assert dec.feed(int(0.6 * STEP)) == 0
    assert dec.feed(int(0.2 * STEP)) == -1     # back past 1 - 0.75


def test_fast_spin_between_polls_counts_all_clicks():
    dec = KnobDecoder()
    dec.feed(0)
    assert dec.feed(int(5.6 * STEP)) == 5      # 6th click needs 5.75 steps
    assert dec.feed(int(6.8 * STEP)) == 2      # past 5.75 and 6.75


def test_invert():
    dec = KnobDecoder(invert=True)
    dec.feed(0)
    assert turn(dec, 0, 3 * STEP) == -3


def test_none_reading_is_ignored():
    dec = KnobDecoder()
    dec.feed(0)
    assert dec.feed(None) == 0
    assert dec.feed(int(STEP)) == 1


def test_bad_params():
    with pytest.raises(ValueError):
        KnobDecoder(clicks_per_rev=0)
    with pytest.raises(ValueError):
        KnobDecoder(hysteresis=0.5)


def test_accelerator_tiers():
    acc = Accelerator(tiers=((0.035, 4), (0.08, 2)))
    assert acc.apply(1, 0.0) == 1          # first click: no history
    assert acc.apply(1, 0.5) == 1          # slow
    assert acc.apply(1, 0.55) == 2         # 50 ms per click
    assert acc.apply(1, 0.57) == 4         # 20 ms per click
    assert acc.apply(-2, 0.60) == -8       # 15 ms per click, direction kept
    assert acc.apply(0, 0.61) == 0
