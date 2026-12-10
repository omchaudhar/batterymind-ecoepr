"""The figures' arithmetic.

A chart that is 99.97% wide looks like a rendering bug, and a chart that
claims a share it cannot support is worse than no chart. Both are arithmetic,
so both are testable here rather than guessed at in a browser.
"""

from __future__ import annotations

from decimal import Decimal

from ecoepr.web.figures import LABEL_MIN_PERCENT, magnitudes, strip

D = Decimal


def widths(segments) -> list[Decimal]:
    return [s.width for s in segments]


# --- The bar adds up -----------------------------------------------------


def test_widths_sum_to_exactly_one_hundred():
    """Three equal thirds is the case that breaks naive rounding: 33.33
    three times is 99.99, and the bar ends a sliver short of its track."""
    segments = strip([("a", D(1), False), ("b", D(1), False), ("c", D(1), False)])
    assert sum(widths(segments)) == D(100)


def test_widths_sum_to_one_hundred_on_the_real_quarter():
    segments = strip(
        [
            ("AUTOMOTIVE", D("7012.500"), False),
            ("EV", D("223224.500"), True),
            ("INDUSTRIAL", D("8010.000"), False),
            ("PORTABLE", D("108098.010"), True),
        ]
    )
    assert sum(widths(segments)) == D(100)


def test_a_single_part_takes_the_whole_bar():
    assert widths(strip([("only", D("12.5"), False)])) == [D(100)]


def test_the_rounding_loss_goes_to_the_largest_remainder():
    """Not to the first segment, and not to the biggest one: to whichever
    lost most in the flooring. Otherwise the same segment absorbs the error
    every time and drifts visibly wide."""
    segments = strip([("a", D(1), False), ("b", D(1), False), ("c", D(1), False)])
    assert sorted(widths(segments)) == [D("33.33"), D("33.33"), D("33.34")]


# --- The label and the width are different numbers -----------------------


def test_the_label_shows_the_true_share_not_the_layout_width():
    segments = strip([("a", D(1), False), ("b", D(1), False), ("c", D(1), False)])
    percents = {s.percent for s in segments}
    assert percents == {D("33.3")}, "every third is 33.3%, however the bar rounds"


def test_percent_is_the_honest_share_of_an_explicit_total():
    """Half the quarter, drawn against the quarter, reads as half - and
    leaves the other half of the bar as bare track."""
    segments = strip([("half", D(50), False)], total=D(100))
    assert segments[0].percent == D("50.0")
    assert segments[0].width == D(50)
    assert sum(widths(segments)) < D(100), "the remainder stays unpainted"


# --- Degenerate inputs ---------------------------------------------------


def test_nothing_to_draw_is_an_empty_bar_not_a_crash():
    assert strip([]) == []
    assert strip([("a", D(0), False)]) == []
    assert strip([("a", D(1), False)], total=D(0)) == []


def test_a_zero_value_is_dropped_rather_than_drawn_as_a_hairline():
    segments = strip([("a", D(1), False), ("zero", D(0), False)])
    assert [s.label for s in segments] == ["a"]


# --- Uncertainty and labelling ------------------------------------------


def test_uncertainty_rides_with_the_segment():
    segments = strip([("solid", D(1), False), ("soft", D(1), True)])
    assert [s.uncertain for s in segments] == [False, True]


def test_a_thin_segment_is_labelled_outside_itself():
    segments = strip([("big", D(99), False), ("sliver", D(1), False)])
    assert segments[0].labelled_inside
    assert not segments[1].labelled_inside
    assert segments[1].width < LABEL_MIN_PERCENT


# --- Ranked magnitudes ---------------------------------------------------


def test_magnitudes_scale_to_the_largest_not_to_a_total():
    """The exception masses overlap by design, so they can only be read
    against each other. The largest fills its track."""
    assert magnitudes([D(100), D(50), D(25)]) == [D(100), D(50), D(25)]


def test_magnitudes_on_the_real_exception_list():
    bars = magnitudes([D("103923.000"), D("44067.100"), D("12875.000")])
    assert bars[0] == D(100)
    assert bars[1] == D("42.40")
    assert bars[2] == D("12.39")


def test_magnitudes_survive_an_all_zero_list():
    """An exception that cannot say what it endangers reports zero mass.
    A list of them must not divide by the largest, which is also zero."""
    assert magnitudes([D(0), D(0)]) == [D(0), D(0)]
    assert magnitudes([]) == []


def test_a_caller_with_long_labels_can_raise_the_inside_threshold():
    """An SKU code is sixteen characters. At 9% of the bar it is cut off
    mid-code, and a truncated SKU reads as a different SKU."""
    # Against an explicit whole, so the values read as the shares they are.
    parts = [("SE-2W-LFP-48V30", D(48), False), ("SE-3W-LFP-60V120", D(9), False)]
    default = strip(parts, total=D(100))
    assert default[1].labelled_inside, "9% clears the short-label default"
    raised = strip(parts, total=D(100), label_min=D(14))
    assert raised[0].labelled_inside
    assert not raised[1].labelled_inside, "below the caller's own threshold"
    assert raised[1].width == default[1].width, "only the label moved"
