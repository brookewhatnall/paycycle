"""Budget rollover."""
from datetime import date
from paycycle import catalog, reports


def _spend(conn, tid, day, cents, cat):
    conn.execute("INSERT INTO transactions(id, product, started_at, date, description, merchant_key, amount_cents, currency,"
                 " state, category_id, category_source, created_at) VALUES (?,'Current',?,?,'Shop','shop',?,'EUR','COMPLETED',?,'user','x')",
                 (tid, day + " 10:00:00", day, -cents, cat))


def _cat(conn, name, rollover=True):
    return catalog.create_category(conn, {"name": name, "rollover": rollover})["id"]


def test_underspend_carries(conn):
    c = _cat(conn, "Groceries")
    catalog.set_plan(conn, "2026-10-10", [{"category_id": c, "amount_cents": 10000}])
    _spend(conn, "a", "2026-10-15", 6000, c)
    assert catalog.available(conn, "2026-11-10")[c] == {"planned": 10000, "carried_in": 4000, "available": 14000}
    assert catalog.available(conn, "2026-10-10")[c]["carried_in"] == 0


def test_overspend_carries_negative(conn):
    c = _cat(conn, "Groceries")
    catalog.set_plan(conn, "2026-10-10", [{"category_id": c, "amount_cents": 10000}])
    _spend(conn, "a", "2026-10-15", 12500, c)
    assert catalog.available(conn, "2026-11-10")[c] == {"planned": 10000, "carried_in": -2500, "available": 7500}


def test_chain_over_three_cycles(conn):
    c = _cat(conn, "Groceries")
    catalog.set_plan(conn, "2026-09-10", [{"category_id": c, "amount_cents": 10000}])
    catalog.set_plan(conn, "2026-11-10", [{"category_id": c, "amount_cents": 8000}])
    _spend(conn, "a", "2026-09-20", 6000, c)      # avail 100 -> carry +40
    _spend(conn, "b", "2026-10-20", 15000, c)     # avail 140 -> carry -10
    _spend(conn, "c", "2026-11-20", 5000, c)      # avail 80-10=70 -> carry +20
    assert catalog.available(conn, "2026-10-10")[c]["available"] == 14000
    assert catalog.available(conn, "2026-11-10")[c] == {"planned": 8000, "carried_in": -1000, "available": 7000}
    assert catalog.available(conn, "2026-12-10")[c] == {"planned": 8000, "carried_in": 2000, "available": 10000}


def test_rollover_off_and_untouched_categories(conn):
    c = _cat(conn, "Groceries")
    plain = _cat(conn, "Fun", rollover=False)
    catalog.set_plan(conn, "2026-10-10", [{"category_id": c, "amount_cents": 10000}, {"category_id": plain, "amount_cents": 5000}])
    _spend(conn, "a", "2026-10-15", 7000, c)
    _spend(conn, "b", "2026-10-15", 1000, plain)
    assert catalog.available(conn, "2026-11-10")[plain] == {"planned": 5000, "carried_in": 0, "available": 5000}
    catalog.update_category(conn, c, {"rollover": False})
    assert catalog.available(conn, "2026-11-10")[c]["carried_in"] == 0


def test_carry_keeps_category_with_zero_plan(conn):
    c = _cat(conn, "Holiday")
    catalog.set_plan(conn, "2026-10-10", [{"category_id": c, "amount_cents": 10000}])
    catalog.set_plan(conn, "2026-11-10", [{"category_id": c, "amount_cents": 0}])
    assert catalog.available(conn, "2026-11-10")[c] == {"planned": 0, "carried_in": 10000, "available": 10000}
    assert c not in catalog.effective_plan(conn, "2026-11-10")


def test_summary_totals(conn):
    c = _cat(conn, "Groceries")
    plain = _cat(conn, "Fun", rollover=False)
    catalog.set_plan(conn, "2026-10-10", [{"category_id": c, "amount_cents": 10000}, {"category_id": plain, "amount_cents": 5000}])
    _spend(conn, "a", "2026-10-15", 6000, c)
    _spend(conn, "b", "2026-11-12", 2000, c)
    s = reports.summary(conn, date(2026, 11, 10), today=date(2026, 11, 12))
    t = s["totals"]
    assert (t["planned"], t["carried_in"], t["budgeted"]) == (15000, 4000, 19000)
    assert t["left"] == 19000 - 2000
    g = next(x for x in s["ungrouped"] if x["id"] == c)
    assert (g["rollover"], g["planned"], g["carried_in"], g["budget"]) == (True, 10000, 4000, 14000)
    tr = reports.trends(conn, 2, category_id=c, today=date(2026, 11, 12))["cycles"]
    assert [x["budget"] for x in tr] == [10000, 14000]
