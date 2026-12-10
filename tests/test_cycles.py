from datetime import date
import pytest
from paycycle.cycles import cycle_start, cycle_end, next_cycle_start, prev_cycle_start, cycle_label, cycle_day, recent_cycles


def test_on_or_after_start_day():
    assert cycle_start(date(2026, 12, 10)) == date(2026, 12, 10)
    assert cycle_start(date(2026, 12, 31)) == date(2026, 12, 10)


def test_before_start_day_is_previous_month():
    assert cycle_start(date(2026, 12, 9)) == date(2026, 11, 10)


def test_january_rolls_back_into_december():
    assert cycle_start(date(2027, 1, 5)) == date(2026, 12, 10)


def test_end_and_neighbours():
    assert cycle_end(date(2026, 12, 10)) == date(2027, 1, 9)
    assert next_cycle_start(date(2026, 12, 10)) == date(2027, 1, 10)
    assert prev_cycle_start(date(2027, 1, 10)) == date(2026, 12, 10)


def test_label_and_day():
    assert cycle_label(date(2026, 11, 10)) == "10 Nov – 9 Dec 2026"
    assert cycle_label(date(2026, 12, 10)) == "10 Dec 2026 – 9 Jan 2027"
    assert cycle_day(date(2026, 11, 10), date(2026, 11, 10)) == 1
    assert cycle_day(date(2026, 12, 9), date(2026, 11, 10)) == 30


def test_recent_cycles_oldest_first():
    assert recent_cycles(date(2026, 12, 10), 3) == [date(2026, 10, 10), date(2026, 11, 10), date(2026, 12, 10)]


def test_start_day_bounds():
    with pytest.raises(ValueError):
        cycle_start(date(2026, 1, 1), 29)
