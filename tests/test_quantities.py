"""Decimal arithmetic, unit parsing and the KG bypass."""

from __future__ import annotations

from decimal import Decimal

import pytest

from ecoepr.enums import Unit
from ecoepr.quantities import (
    D,
    QuantityError,
    dsum,
    fmt_kg,
    kg,
    parse_unit,
    to_pieces,
    try_D,
    variance_fraction,
)


# --- Decimal coercion -----------------------------------------------------


def test_floats_do_not_bring_their_binary_expansion():
    """The whole reason this module exists."""
    assert D(0.1) == Decimal("0.1")
    assert D(0.1) != Decimal(0.1)  # Decimal(float) keeps the 55-bit expansion


def test_decimal_arithmetic_is_exact_where_float_is_not():
    assert D("0.1") * 3 == Decimal("0.3")
    assert 0.1 * 3 != 0.3  # the bug we are avoiding


@pytest.mark.parametrize(
    "value,expected",
    [
        ("10", Decimal(10)),
        (" 10 ", Decimal(10)),
        ("1,250", Decimal(1250)),
        ("₹ 1,250.50", Decimal("1250.50")),
        ("-4", Decimal(-4)),
        ("0", Decimal(0)),
        (7, Decimal(7)),
        (Decimal("3.5"), Decimal("3.5")),
    ],
)
def test_accepted_numbers(value, expected):
    assert D(value) == expected


@pytest.mark.parametrize("value", ["", "   ", None, "twelve", "N/A", "-"])
def test_rejected_numbers(value):
    with pytest.raises(QuantityError):
        D(value)
    assert try_D(value) is None


def test_booleans_are_refused():
    # bool is an int subclass, so True would otherwise read as a quantity of 1.
    with pytest.raises(QuantityError):
        D(True)


def test_kg_quantizes_to_the_gram():
    assert kg("1.23456") == Decimal("1.235")
    assert kg("1.2344") == Decimal("1.234")
    assert str(kg(10)) == "10.000"


def test_dsum_starts_from_an_exact_zero_and_skips_none():
    assert dsum(["0.1", "0.2"]) == Decimal("0.3")
    assert dsum([]) == Decimal(0)
    assert dsum(["1", None, "2"]) == Decimal(3)


# --- Variance -------------------------------------------------------------


def test_variance_is_symmetric():
    assert variance_fraction(D(100), D(103)) == variance_fraction(D(103), D(100))


def test_variance_is_measured_against_the_larger_side():
    assert variance_fraction(D(100), D(103)) == Decimal("0.029126")


def test_variance_of_two_zeros_is_undefined_not_zero():
    assert variance_fraction(D(0), D(0)) is None


def test_variance_against_zero_is_total():
    assert variance_fraction(D(50), D(0)) == Decimal("1.000000")


# --- Units ----------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("PCS", Unit.PCS),
        ("pcs", Unit.PCS),
        ("Nos.", Unit.PCS),
        ("pieces", Unit.PCS),
        ("EA", Unit.PCS),
        ("SET", Unit.SETS),
        ("sets", Unit.SETS),
        ("KG", Unit.KG),
        ("Kgs", Unit.KG),
        ("kilograms", Unit.KG),
    ],
)
def test_parse_unit(text, expected):
    assert parse_unit(text) is expected


@pytest.mark.parametrize("text", ["CARTONS", "boxes", "", None, "litres"])
def test_unrecognised_units_are_none_not_guessed(text):
    assert parse_unit(text) is None


def test_pieces_pass_straight_through():
    pieces, direct, error = to_pieces(D(10), Unit.PCS, None)
    assert (pieces, direct, error) == (D(10), None, None)


def test_sets_are_expanded_by_the_master_set_size():
    pieces, direct, error = to_pieces(D(3), Unit.SETS, D(4))
    assert pieces == D(12)
    assert direct is None
    assert error is None


def test_sets_without_a_set_size_is_an_error_not_a_guess():
    pieces, direct, error = to_pieces(D(3), Unit.SETS, None)
    assert pieces is None
    assert error == "R2_MISSING_SET_SIZE"


def test_a_zero_set_size_is_treated_as_missing():
    _, _, error = to_pieces(D(3), Unit.SETS, D(0))
    assert error == "R2_MISSING_SET_SIZE"


def test_kg_lines_carry_mass_and_no_piece_count():
    """The KG bypass. A piece count here would be multiplied by a pack weight
    further down the pipeline and invent mass out of nothing."""
    pieces, direct, error = to_pieces(D("250.5"), Unit.KG, None)
    assert pieces is None
    assert direct == Decimal("250.500")
    assert error is None


def test_fmt_kg():
    assert fmt_kg(D("1234.5")) == "1,234.500 kg"
    assert fmt_kg(None) == "-"
