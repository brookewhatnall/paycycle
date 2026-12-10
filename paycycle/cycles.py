"""Pay cycles: start_day of one month to the day before start_day of the next (default 10th–9th)."""
from datetime import date, timedelta


def _check(start_day: int) -> None:
    if not 1 <= start_day <= 28:
        raise ValueError("cycle start day must be 1-28")


def _shift(d: date, months: int) -> date:
    m = d.month - 1 + months
    return date(d.year + m // 12, m % 12 + 1, d.day)


def cycle_start(d: date, start_day: int = 10) -> date:
    _check(start_day)
    first = d.replace(day=start_day) if d.day >= start_day else _shift(d.replace(day=start_day), -1)
    return first


def next_cycle_start(start: date) -> date:
    return _shift(start, 1)


def prev_cycle_start(start: date) -> date:
    return _shift(start, -1)


def cycle_end(start: date) -> date:
    return next_cycle_start(start) - timedelta(days=1)


def cycle_day(d: date, start: date) -> int:
    return (d - start).days + 1


def cycle_label(start: date) -> str:
    end = cycle_end(start)
    if start.year == end.year:
        return f"{start.day} {start:%b} – {end.day} {end:%b %Y}"
    return f"{start.day} {start:%b %Y} – {end.day} {end:%b %Y}"


def recent_cycles(current_start: date, n: int) -> list[date]:
    out = [current_start]
    for _ in range(n - 1):
        out.append(prev_cycle_start(out[-1]))
    return out[::-1]
