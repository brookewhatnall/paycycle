import pytest
from paycycle.money import to_cents, fmt_eur


@pytest.mark.parametrize("text,cents", [("-23.50", -2350), ("2400.00", 240000), ("0.25", 25), ("", 0), (" 1,234.56 ", 123456), ("-0.01", -1)])
def test_to_cents(text, cents):
    assert to_cents(text) == cents


def test_to_cents_rejects_garbage():
    with pytest.raises(ValueError):
        to_cents("12,5O")


def test_fmt_eur():
    assert fmt_eur(-123456) == "-€1,234.56"
    assert fmt_eur(65000) == "€650"
    assert fmt_eur(1099) == "€10.99"
