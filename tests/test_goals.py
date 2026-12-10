"""Savings goals, including goals that track a product balance."""
from datetime import date
import pytest
from paycycle import catalog, goals


def _row(conn, tid, day, cents, cat=None, product="Current", balance=None, t="10:00:00"):
    conn.execute("INSERT INTO transactions(id, product, started_at, date, description, merchant_key, amount_cents, currency,"
                 " state, balance_cents, category_id, category_source, created_at)"
                 " VALUES (?,?,?,?,'Move','move',?,'EUR','COMPLETED',?,?,?,'x')",
                 (tid, product, f"{day} {t}", day, cents, balance, cat, "user" if cat else "none"))


def test_contributions_from_savings_rows_including_withdrawal(conn):
    sav = catalog.create_category(conn, {"name": "Savings", "kind": "savings"})["id"]
    g = goals.create_goal(conn, {"name": "Emergency fund", "target_cents": 400000, "category_id": sav, "start_cents": 50000},
                          today=date(2026, 11, 20))
    _row(conn, "a", "2026-10-12", -30000, sav)        # moved to savings
    _row(conn, "b", "2026-11-11", -20000, sav)
    _row(conn, "c", "2026-11-15", 5000, sav)          # took some back
    got = goals.get_goal(conn, g["id"], date(2026, 11, 20))
    assert got["saved_cents"] == 50000 + 30000 + 20000 - 5000
    assert got["this_cycle_cents"] == 15000
    assert got["done"] is False and got["on_track"] is None and got["per_cycle_needed"] is None


def test_pace_across_year_boundary(conn):
    sav = catalog.create_category(conn, {"name": "Savings", "kind": "savings"})["id"]
    _row(conn, "a", "2026-12-11", -20000, sav)
    g = goals.create_goal(conn, {"name": "Trip", "target_cents": 100000, "target_date": "2027-03-01", "category_id": sav},
                          today=date(2026, 12, 15))
    # cycles: 10 Dec, 10 Jan, 10 Feb (contains 1 Mar) -> 3; remaining 800 -> 266.67 -> ceil 26667
    assert (g["cycles_left"], g["per_cycle_needed"], g["this_cycle_cents"], g["on_track"]) == (3, 26667, 20000, False)
    assert goals.cycles_left(date(2026, 12, 10), date(2026, 1, 1), 10) == 1      # past date -> min 1
    done = goals.update_goal(conn, g["id"], {"start_cents": 90000}, today=date(2026, 12, 15))
    assert done["done"] is True and done["per_cycle_needed"] == 0 and done["on_track"] is True


def test_validation(conn):
    fun = catalog.create_category(conn, {"name": "Fun"})["id"]
    sav = catalog.create_category(conn, {"name": "Savings", "kind": "savings"})["id"]
    with pytest.raises(ValueError, match="savings"):
        goals.create_goal(conn, {"name": "X", "target_cents": 100, "category_id": fun})
    with pytest.raises(ValueError):
        goals.create_goal(conn, {"name": "X", "target_cents": 0})
    with pytest.raises(ValueError):
        goals.create_goal(conn, {"name": "X", "target_cents": 100, "target_date": "next june"})
    with pytest.raises(ValueError):
        goals.create_goal(conn, {"name": "X", "target_cents": 100, "colour": "blue"})
    with pytest.raises(ValueError, match="not both"):
        goals.create_goal(conn, {"name": "X", "target_cents": 100, "category_id": sav, "product": "Deposit"})
    g = goals.create_goal(conn, {"name": "X", "target_cents": 100, "product": "Deposit"})
    with pytest.raises(ValueError, match="not both"):
        goals.update_goal(conn, g["id"], {"category_id": sav})
    assert goals.update_goal(conn, g["id"], {"product": None, "category_id": sav})["category_id"] == sav
    with pytest.raises(ValueError):
        goals.create_goal(conn, {"name": "x", "target_cents": 100})               # duplicate name
    with pytest.raises(LookupError):
        goals.update_goal(conn, 999, {"name": "Y"})


def test_archive_hides_it(conn):
    g = goals.create_goal(conn, {"name": "Car", "target_cents": 100000, "start_cents": 1000})
    assert [x["name"] for x in goals.list_goals(conn, date(2026, 12, 10))] == ["Car"]
    goals.archive_goal(conn, g["id"])
    assert goals.list_goals(conn, date(2026, 12, 10)) == []
    assert len(goals.list_goals(conn, date(2026, 12, 10), include_archived=True)) == 1


def test_product_balance_goal_with_interest(conn):
    _row(conn, "d0", "2026-11-05", 50000, product="Deposit", balance=50000)
    _row(conn, "d1", "2026-12-11", 30000, product="Deposit", balance=80000)
    _row(conn, "i1", "2026-12-12", 12, product="Deposit", balance=80012, t="02:00:00")       # daily interest
    _row(conn, "i2", "2026-12-12", 13, product="Deposit", balance=80025, t="03:00:00")       # same day, later
    _row(conn, "nz", "2026-12-13", 5000, product="Deposit", balance=999999)
    conn.execute("UPDATE transactions SET currency='USD' WHERE id='nz'")                    # other currency ignored
    g = goals.create_goal(conn, {"name": "Savings vault goal", "target_cents": 400000, "product": "Deposit",
                                 "target_date": "2027-06-01"}, today=date(2026, 12, 15))
    assert g["saved_cents"] == 80025
    assert g["this_cycle_cents"] == 80025 - 50000
    assert g["cycles_left"] == 6                                    # Dec, Jan, Feb, Mar, Apr, May (10 May-9 Jun holds 1 Jun)
    assert g["per_cycle_needed"] == 53330                           # ceil(319975 / 6)
    prods = {p["product"]: p for p in goals.products(conn)}
    assert prods["Deposit"]["last_balance_cents"] == 80025 and prods["Deposit"]["counted"] is False
    assert set(prods) == {"Deposit"} and prods["Deposit"]["last_date"] == "2026-12-13"
