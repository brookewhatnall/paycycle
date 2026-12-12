"""Weekly digest."""
from datetime import date
from paycycle import catalog, digest, goals, recurring


def _add(conn, tid, day, desc, cents, cat=None):
    from paycycle.merchants import merchant_key
    conn.execute("INSERT INTO transactions(id, product, started_at, date, description, merchant_key, amount_cents, currency,"
                 " state, category_id, category_source, created_at) VALUES (?,'Current',?,?,?,?,?,'EUR','COMPLETED',?,?,'x')",
                 (tid, day + " 10:00:00", day, desc, merchant_key(desc), cents, cat, "user" if cat else "none"))


def _scenario(conn):
    eat = catalog.create_category(conn, {"name": "Eating out"})["id"]
    groc = catalog.create_category(conn, {"name": "Groceries"})["id"]
    fun = catalog.create_category(conn, {"name": "Fun"})["id"]
    catalog.set_plan(conn, "2026-12-10", [{"category_id": eat, "amount_cents": 5000}, {"category_id": groc, "amount_cents": 30000}])
    _add(conn, "p1", "2026-11-11", "QuickBite", -2000, eat)
    _add(conn, "a", "2026-12-11", "QuickBite", -8000, eat)              # 30 over
    _add(conn, "b", "2026-12-12", "Corner Grocer", -6000, groc)
    _add(conn, "c", "2026-12-12", "Cinema", -1500, fun)
    _add(conn, "u", "2026-12-12", "Mystery shop", -700)
    _add(conn, "g1", "2026-11-18", "Gym", -4500)
    _add(conn, "n1", "2026-11-30", "StreamFlix.com", -1399)
    recurring.track(conn, "g1", 30, "bill")                          # due 18 Dec: inside 7 days of 14 Dec
    recurring.track(conn, "n1", 30, "subscription")                  # due 30 Dec: outside
    goals.create_goal(conn, {"name": "Trip", "target_cents": 100000, "start_cents": 25000})


def test_digest_contents(conn):
    _scenario(conn)
    text = digest.digest(conn, date(2026, 12, 14))
    lines = text.splitlines()
    assert lines[0] == "Budget week — 10 Dec–9 Jan, day 5 of 31"      # calendar day; data staleness is its own line
    assert "Spent €162 (vs €20 at this point last cycle, +710%)" in text
    assert "€22 spent outside budgets" in text
    assert "€151.01 left after bills outside budgets" in text
    assert "Over budget: Eating out €30 over" in text
    assert "Groceries" not in text.split("Over budget:")[1].splitlines()[0]
    assert "Top: Eating out €80 · Groceries €60 · Cinema" not in text  # top uses category names, not merchants
    assert "Top: Eating out €80 · Groceries €60 · Fun €15" in text
    assert "Gym €45 (18 Dec)" in text and "StreamFlix" not in text
    assert "Goal Trip: €250 of €1,000, €750 to go" in text
    assert "1 payment needs a category" in text
    assert "Data up to 12 Dec" in text
    assert len(text) <= 900


def test_no_overspend_no_bills_and_fresh_data(conn):
    eat = catalog.create_category(conn, {"name": "Eating out"})["id"]
    catalog.set_plan(conn, "2026-12-10", [{"category_id": eat, "amount_cents": 5000}])
    _add(conn, "a", "2026-12-11", "QuickBite", -1000, eat)
    _add(conn, "z", "2027-01-09", "QuickBite", -1000, eat)                 # coverage reaches the cycle end
    text = digest.digest(conn, date(2026, 12, 14))
    assert "Over budget: none" in text
    assert "Bills due in the next 7 days: none" in text
    assert "Data up to" not in text and "need" not in text


def test_length_bound_with_many_items(conn):
    for i in range(30):
        cid = catalog.create_category(conn, {"name": f"Category number {i:02d} with a long name"})["id"]
        catalog.set_plan(conn, "2026-12-10", [{"category_id": cid, "amount_cents": 100}])
        _add(conn, f"t{i}", "2026-12-11", f"Shop {i}", -99999, cid)
        goals.create_goal(conn, {"name": f"Goal {i:02d} with quite a long name", "target_cents": 100000})
    text = digest.digest(conn, date(2026, 12, 14))
    assert len(text) <= 900 and "and 26 more" in text


def test_empty_db(conn):
    text = digest.digest(conn, date(2026, 12, 10))
    assert text.startswith("Budget week — 10 Dec–9 Jan, day 1 of 31") and "No statement imported yet" in text
