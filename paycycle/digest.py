"""Weekly digest: plain text under ~900 characters, no markdown tables."""
from datetime import date, timedelta

from . import reports
from .cycles import cycle_end
from .money import fmt_eur

MAX_CHARS = 900


def _short_label(start: date) -> str:
    end = cycle_end(start)
    return f"{start.day} {start:%b}–{end.day} {end:%b}"


def _names(items: list[str], limit: int = 4) -> str:
    more = len(items) - limit
    return ", ".join(items[:limit]) + (f" and {more} more" if more > 0 else "")


def digest(conn, today: date) -> str:
    s = reports.summary(conn, None, today)
    t, cyc = s["totals"], s["cycle"]
    start = date.fromisoformat(cyc["start"])
    cal_day = max(1, min(cyc["days"], (today - start).days + 1))      # calendar day; staleness gets its own line
    lines = [f"Budget week — {_short_label(start)}, day {cal_day} of {cyc['days']}"]

    spent = f"Spent {fmt_eur(t['spent'])}"
    prev = t["spent_prev_same_day"]
    if prev > 0:
        pct = round((t["spent"] - prev) * 100 / prev)
        spent += f" (vs {fmt_eur(prev)} at this point last cycle, {'+' if pct >= 0 else ''}{pct}%)"
    else:
        spent += f" (vs {fmt_eur(prev)} at this point last cycle)"
    lines.append(spent)

    if t["budgeted"] or t["planned"] or t["carried_in"]:
        lines.append(f"{fmt_eur(t['spent_unbudgeted'])} spent outside budgets")
        lines.append(f"{fmt_eur(t['safe_to_spend'])} left after bills outside budgets ({fmt_eur(t['per_day'])} a day)")
    else:
        lines.append("No budget set for this cycle")

    cats = [c for g in s["groups"] for c in g["categories"]] + s["ungrouped"]
    over = sorted((c for c in cats if (c["planned"] or c["carried_in"]) and c["spent"] > c["budget"]),
                  key=lambda c: c["budget"] - c["spent"])
    lines.append("Over budget: " + (_names([f"{c['name']} {fmt_eur(c['spent'] - c['budget'])} over" for c in over])
                                    if over else "none"))

    top = sorted((c for c in cats if c["spent"] > 0), key=lambda c: -c["spent"])[:3]
    if top:
        lines.append("Top: " + " · ".join(f"{c['name']} {fmt_eur(c['spent'])}" for c in top))

    bills = reports.due_in_window(conn, today - timedelta(days=1), today + timedelta(days=7))
    if bills:
        lines.append("Bills due in the next 7 days: " + _names(
            [f"{b['label']} {'about ' if b['varies'] else ''}{fmt_eur(b['typical_cents'])} "
             f"({date.fromisoformat(b['next_due']).day} {date.fromisoformat(b['next_due']):%b})" for b in bills], 3))
    else:
        lines.append("Bills due in the next 7 days: none")

    for g in s["goals"][:4]:
        if g["done"]:
            state = "done"
        elif g["on_track"] is None:
            state = f"{fmt_eur(g['remaining_cents'])} to go"
        elif g["on_track"]:
            state = "on track"
        else:
            state = f"behind by {fmt_eur(g['per_cycle_needed'] - g['this_cycle_cents'])} this cycle"
        lines.append(f"Goal {g['name']}: {fmt_eur(g['saved_cents'])} of {fmt_eur(g['target_cents'])}, {state}")

    if t["uncategorized_count"]:
        n = t["uncategorized_count"]
        lines.append(f"{n} payment{'s' if n != 1 else ''} need{'s' if n == 1 else ''} a category")
    if cyc["coverage_until"] is None:
        lines.append("No statement imported yet")
    elif cyc["partial"]:
        d = date.fromisoformat(cyc["coverage_until"])
        lines.append(f"Data up to {d.day} {d:%b}")

    text = "\n".join(lines)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS - 1].rstrip() + "…"
    return text
