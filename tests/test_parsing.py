import pytest

from sfwc_metrics.parsing import (MISSING, RECORDED, UNAVAILABLE, UNREADABLE, format_value,
                                  parse_display)


def test_thousands_separator():
    p = parse_display("5,029")
    assert (p.value, p.status, p.is_rounded, p.display) == (5029, RECORDED, False, "5,029")


def test_abbreviated_value_is_rounded():
    p = parse_display("1.6K")
    assert p.value == 1600 and p.is_rounded and p.display == "1.6K"
    assert parse_display("2M").value == 2_000_000
    assert parse_display("12.3k").value == 12300


def test_dashes_are_unavailable_not_zero():
    for t in ("--", "—", "–"):
        p = parse_display(t)
        assert p.status == UNAVAILABLE and p.value is None


@pytest.mark.parametrize("blank", [None, "", "   ", float("nan")])
def test_blank_is_missing_not_zero(blank):
    p = parse_display(blank)
    assert p.status == MISSING and p.value is None


def test_genuine_zero_preserved():
    p = parse_display("0")
    assert p.status == RECORDED and p.value == 0
    assert parse_display(0).value == 0


def test_percentages():
    p = parse_display("1.2%", "percent")
    assert p.value == 1.2 and p.status == RECORDED
    assert parse_display("98.8 %", "percent").value == 98.8
    assert parse_display("<1%", "percent").is_rounded
    assert parse_display("140%", "percent").status == UNREADABLE


def test_ambiguous_or_garbage_is_unreadable():
    assert parse_display("5.029").status == UNREADABLE  # could be European thousands
    assert parse_display("5O29").status == UNREADABLE
    assert parse_display("?").status == UNREADABLE
    assert parse_display("12%").status == UNREADABLE  # percent where a count is expected


def test_format():
    assert format_value(5029) == "5,029"
    assert format_value(1600, is_rounded=True) == "≈1,600"
    assert format_value(1.2, "percent") == "1.2%"
    assert format_value(None) == ""
    assert "unavailable" in format_value(None, status=UNAVAILABLE)
