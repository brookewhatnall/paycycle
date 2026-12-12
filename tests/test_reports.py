from datetime import date
import pytest
from paycycle import importer, catalog, rules, reports, recurring
from conftest import FIXTURES


def _setup(conn):
    importer.import_csv(conn, (FIXTURES / "revolut_sample.csv").read_text(), "s.csv", "tab", today=date(2026, 11, 20))
    food = catalog.create_group(conn, {"name": "Food"})["id"]
    eat = catalog.create_category(conn, {"name": "Eating out", "group_id": food})["id"]
    inc = catalog.create_category(conn, {"name": "Salary", "kind": "income"})["id"]
    sav = catalog.create_category(conn, {"name": "Savings", "kind": "savings"})["id"]
    ids = dict((r["description"], r["id"]) for r in conn.execute("SELECT id, description FROM transactions WHERE product='Current'"))
    rules.set_category(conn, ids["QuickBite"], eat)
    rules.set_category(conn, ids["Payment from Example Employer GmbH"], inc)
    rules.set_category(conn, ids["To pocket EUR Savings from EUR"], sav)
    catalog.set_plan(conn, "2026-11-10", [{"category_id": eat, "amount_cents": 10000}], income_cents=240000)
    return eat


def test_summary_numbers(conn):
    eat = _setup(conn)
    s = reports.summary(conn, date(2026, 11, 10), today=date(2026, 11, 20))
    t = s["totals"]
    # spending: QuickBite 2x23.50 (filed) + Corner Grocer 41.20 + USD exchange 50.25 + StreamFlix 13.99 (uncategorised outflows)
    assert t["spent"] == 4700 + 4120 + 5025 + 1399
    assert t["budgeted"] == 10000 and t["left"] == 10000 - 4700
    assert t["income"] == 240000 and t["saved"] == 20000
    assert s["uncategorized"]["count"] == 3
    assert s["groups"][0]["categories"][0]["id"] == eat
    assert len(s["daily"]["this"]) == 30 and s["daily"]["this"][1] == 4700
    assert s["cycle"]["coverage_until"] == "2026-11-16" and s["cycle"]["partial"] is True


def test_savings_product_row_never_counts(conn):
    _setup(conn)
    s = reports.summary(conn, date(2026, 11, 10), today=date(2026, 11, 20))
    assert s["totals"]["income"] == 240000      # the +200 on the Savings product is not income


# --- edge cases ----------------------------------------------------------------------------------

def _add(conn, tid, day, desc, cents, fee=0, currency="EUR", product="Current", cat=None):
    from paycycle.merchants import merchant_key
    conn.execute("INSERT INTO transactions(id, product, started_at, date, description, merchant_key, amount_cents, fee_cents,"
                 " currency, state, category_id, category_source, created_at) VALUES (?,?,?,?,?,?,?,?,?,'COMPLETED',?,?,'x')",
                 (tid, product, day + " 10:00:00", day, desc, merchant_key(desc), cents, fee, currency, cat,
                  "user" if cat else "none"))


def test_payload_shape_and_contract_fields(conn):
    _setup(conn)
    s = reports.summary(conn, date(2026, 11, 10), today=date(2026, 11, 20))
    assert set(s) >= {"cycle", "prev", "cycles", "totals", "groups", "ungrouped", "uncategorized", "daily", "upcoming", "goals"}
    assert set(s["cycle"]) == {"start", "end", "label", "day", "days", "is_current", "coverage_until", "partial"}
    assert set(s["totals"]) >= {"spent", "spent_prev_same_day", "spent_prev_full", "budgeted", "left", "bills_due",
                                "safe_to_spend", "per_day", "income", "income_planned", "saved", "uncategorized_count",
                                "non_eur_count", "planned", "carried_in"}
    g = s["groups"][0]
    assert set(g) >= {"id", "name", "colour", "icon", "spent", "budget", "prev_same_day", "prev_full", "categories"}
    assert set(g["categories"][0]) >= {"id", "name", "colour", "icon", "has_logo", "kind", "spent", "budget",
                                       "prev_same_day", "prev_full", "count", "rollover", "planned", "carried_in"}
    assert s["cycle"]["day"] == 7                  # min(today 20th, coverage 16th) -> day 7
    assert s["cycle"]["is_current"] is True and s["prev"]["start"] == "2026-10-10"
    assert s["cycles"][-1]["start"] == "2026-11-10"
    assert s["totals"]["days_left"] == 20 and s["totals"]["per_day"] == (5300 // 20)


def test_summary_separates_spending_outside_budgets_from_rollover_and_bills(conn):
    carry = catalog.create_category(conn, {"name": "Groceries", "rollover": True})["id"]
    over = catalog.create_category(conn, {"name": "Travel", "rollover": True})["id"]
    no_plan = catalog.create_category(conn, {"name": "Gifts"})["id"]
    catalog.set_plan(conn, "2026-10-10", [{"category_id": carry, "amount_cents": 10000},
                                         {"category_id": over, "amount_cents": 2000}])
    catalog.set_plan(conn, "2026-11-10", [{"category_id": over, "amount_cents": 0}])
    _add(conn, "a", "2026-10-12", "Market", -7000, cat=carry)
    _add(conn, "b", "2026-10-18", "Train", -2500, cat=over)
    _add(conn, "gym", "2026-10-18", "Gym", -2000, cat=no_plan)
    _add(conn, "c", "2026-11-11", "Market", -3500, cat=carry)
    _add(conn, "d", "2026-11-12", "Train", -500, cat=over)
    _add(conn, "e", "2026-11-12", "Florist", -1200, cat=no_plan)
    _add(conn, "f", "2026-11-13", "Mystery shop", -800)
    recurring.track(conn, "b", 30, "bill")
    recurring.track(conn, "gym", 30, "bill")
    s = reports.summary(conn, None, today=date(2026, 11, 14))
    t = s["totals"]
    assert (t["spent"], t["spent_budgeted"], t["spent_unbudgeted"]) == (6000, 4000, 2000)
    assert s["uncategorized"]["spent"] == 800
    assert (t["planned"], t["carried_in"], t["budgeted"]) == (10000, 2500, 12500)
    assert (t["left"], t["bills_due"], t["bills_due_unbudgeted"], t["safe_to_spend"]) == (8500, 4500, 2000, 6500)


def test_prev_same_day_refunds_fees_and_non_eur(conn):
    eat = catalog.create_category(conn, {"name": "Eating out"})["id"]
    _add(conn, "p1", "2026-10-11", "QuickBite", -1000, cat=eat)
    _add(conn, "p2", "2026-10-25", "QuickBite", -3000, cat=eat)
    _add(conn, "c1", "2026-11-11", "QuickBite", -2000, cat=eat)
    _add(conn, "c2", "2026-11-12", "QuickBite", 500, cat=eat)                       # refund nets against the category
    _add(conn, "c3", "2026-11-12", "Premium plan fee", 0, fee=899)             # fee-only row counts (net = -8.99)
    _add(conn, "c4", "2026-11-12", "Card US", -3000, currency="USD")           # not in totals
    _add(conn, "c5", "2026-11-13", "Closing transaction", 0)                   # zero row: ignored everywhere
    s = reports.summary(conn, date(2026, 11, 10), today=date(2026, 11, 13))
    t = s["totals"]
    assert t["spent"] == 1500 + 899
    assert t["spent_prev_same_day"] == 1000 and t["spent_prev_full"] == 4000
    assert t["non_eur_count"] == 1
    assert s["uncategorized"] == {"spent": 899, "count": 1}
    assert [r["merchant_key"] for r in reports.review_queue(conn)] == ["premium plan fee"]
    tx = {r["id"]: r for r in reports.transactions(conn, cycle=date(2026, 11, 10))["rows"]}
    assert tx["c4"]["counted"] is False and tx["c5"]["counted"] is False and tx["c1"]["counted"] is True


def test_bills_due_safe_to_spend_and_upcoming(conn):
    eat = catalog.create_category(conn, {"name": "Eating out"})["id"]
    subs = catalog.create_category(conn, {"name": "Subscriptions"})["id"]
    catalog.set_plan(conn, "2026-11-10", [{"category_id": eat, "amount_cents": 30000}, {"category_id": subs, "amount_cents": 2000}])
    _add(conn, "a", "2026-11-12", "QuickBite", -5000, cat=eat)
    _add(conn, "gym", "2026-10-20", "Gym", -4500)
    _add(conn, "nf", "2026-10-25", "StreamFlix.com", -1399, cat=subs)
    _add(conn, "late", "2026-11-14", "Corner Grocer", -100)
    recurring.track(conn, "gym", 30, "bill")                 # due 19 Nov: inside (coverage 14 Nov, end 9 Dec]
    recurring.track(conn, "nf", 30, "subscription")          # due 24 Nov, filed in a budgeted category
    s = reports.summary(conn, date(2026, 11, 10), today=date(2026, 11, 14))
    t = s["totals"]
    assert t["bills_due"] == 4500 + 1399
    assert t["bills_due_unbudgeted"] == 4500
    assert t["left"] == 32000 - 5000
    assert t["safe_to_spend"] == 27000 - 4500                # StreamFlix is already reserved inside its budget
    assert t["per_day"] == 22500 // 26
    assert [u["merchant_key"] for u in s["upcoming"]] == ["gym", "streamflix com"]
    assert s["upcoming"][0]["next_due"] == "2026-11-19"
    past = reports.summary(conn, date(2026, 10, 10), today=date(2026, 11, 14))
    assert past["totals"]["bills_due"] == 0 and past["totals"]["per_day"] == 0 and past["cycle"]["partial"] is False


def test_trends_and_by_group(conn):
    g = catalog.create_group(conn, {"name": "Food"})["id"]
    eat = catalog.create_category(conn, {"name": "Eating out", "group_id": g})["id"]
    other = catalog.create_category(conn, {"name": "Other"})["id"]
    catalog.set_plan(conn, "2026-10-10", [{"category_id": eat, "amount_cents": 10000}])
    _add(conn, "a", "2026-10-11", "QuickBite", -1000, cat=eat)
    _add(conn, "b", "2026-11-11", "QuickBite", -2000, cat=eat)
    _add(conn, "c", "2026-11-12", "Shop", -700, cat=other)
    _add(conn, "d", "2026-11-12", "Mystery", -300)
    out = reports.trends(conn, 3, today=date(2026, 11, 20))["cycles"]
    assert [c["start"] for c in out] == ["2026-09-10", "2026-10-10", "2026-11-10"]
    assert out[-1]["spent"] == 3000 and out[-1]["budget"] == 10000 and out[-1]["partial"] is True
    assert out[-1]["by_group"] == {str(g): 2000, "ungrouped": 700, "uncategorized": 300}
    one = reports.trends(conn, 2, category_id=eat, today=date(2026, 11, 20))["cycles"]
    assert [c["spent"] for c in one] == [1000, 2000] and "by_group" not in one[0]
    assert reports.trends(conn, 2, group_id=g, today=date(2026, 11, 20))["cycles"][1]["spent"] == 2000
    with pytest.raises(ValueError):
        reports.trends(conn, 30, today=date(2026, 11, 20))


def test_transactions_filters_and_paging(conn):
    eat = catalog.create_category(conn, {"name": "Eating out"})["id"]
    for i in range(5):
        _add(conn, f"w{i}", f"2026-11-1{i}", "QuickBite 100%_off", -100 * (i + 1), cat=eat)
    _add(conn, "r", "2026-11-12", "Corner Grocer", -999)
    r = reports.transactions(conn, cycle=date(2026, 11, 20), limit=2)
    assert r["total"] == 6 and [x["id"] for x in r["rows"]] == ["w4", "w3"]
    assert reports.transactions(conn, q="100%_")["total"] == 5
    assert reports.transactions(conn, q="%")["total"] == 5          # literal %, not a wildcard
    assert [x["id"] for x in reports.transactions(conn, uncategorized=True)["rows"]] == ["r"]
    assert reports.transactions(conn, category_id=eat)["total"] == 5
    assert reports.transactions(conn, day=date(2026, 11, 12))["total"] == 2
    assert reports.transactions(conn, offset=5)["rows"][0]["id"] == "w0"
