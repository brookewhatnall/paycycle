"""Splits, the ledger view, split templates, zero rows."""
from datetime import date
import pytest
from paycycle import catalog, importer, reports, rules

HEAD = "Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance\n"
RENT = ("Transfer,Savings,2026-11-10 09:00:00,2026-11-10 09:00:00,Example Landlord,-1250.00,0.00,EUR,COMPLETED,500.00\n"
        "Transfer,Savings,2026-11-12 09:00:00,2026-11-12 09:00:00,Payment from Example Housemate,1026.66,0.00,EUR,COMPLETED,1526.66\n"
        "Charge,Current,2026-11-13 09:00:00,2026-11-13 09:00:00,Premium plan fee,0.00,8.99,EUR,COMPLETED,100.00\n"
        "Transfer,Current,2026-11-14 09:00:00,2026-11-14 09:00:00,Closing transaction,0.00,0.00,EUR,COMPLETED,100.00\n")


@pytest.fixture()
def setup(conn):
    from paycycle import db
    db.set_meta(conn, "counted_products", "Current,Savings")       # count the savings pocket too; the code default is Current
    importer.import_csv(conn, HEAD + RENT, "s.csv", "tab", today=date(2026, 11, 20))
    rent = catalog.create_category(conn, {"name": "Rent"})["id"]
    dep = catalog.create_category(conn, {"name": "Housemate deposit", "kind": "transfer"})["id"]
    ids = {r["description"]: r["id"] for r in conn.execute("SELECT id, description FROM transactions")}
    rules.set_category(conn, ids["Example Landlord"], rent)
    return conn, rent, dep, ids


def test_split_lines_must_sum_and_have_2_to_10_lines(setup):
    conn, rent, dep, ids = setup
    hm = ids["Payment from Example Housemate"]
    with pytest.raises(ValueError, match="add up"):
        rules.set_split(conn, hm, [{"category_id": rent, "amount_cents": 65000}, {"category_id": dep, "amount_cents": 37000}])
    with pytest.raises(ValueError):
        rules.set_split(conn, hm, [{"category_id": rent, "amount_cents": 102666}])
    with pytest.raises(ValueError):
        rules.set_split(conn, hm, [{"category_id": 999, "amount_cents": 65000}, {"category_id": dep, "amount_cents": 37666}])
    with pytest.raises(LookupError):
        rules.set_split(conn, "nope", [])


def test_reports_use_split_lines(setup):
    conn, rent, dep, ids = setup
    hm = ids["Payment from Example Housemate"]
    out = rules.set_split(conn, hm, [{"category_id": rent, "amount_cents": 65000, "note": "her half"},
                                     {"category_id": dep, "amount_cents": 37666}])
    assert [x["amount_cents"] for x in out["split"]] == [65000, 37666]
    row = conn.execute("SELECT category_id, category_source FROM transactions WHERE id=?", (hm,)).fetchone()
    assert row[:] == (None, "user")
    s = reports.summary(conn, date(2026, 11, 10), today=date(2026, 11, 20))
    rent_obj = next(c for c in s["ungrouped"] if c["id"] == rent)
    assert rent_obj["spent"] == 60000                                    # 1250 rent minus the 650 paid back
    assert s["totals"]["spent"] == 60000 + 899                           # deposit line is a transfer; fee-only row counts
    assert all(q["merchant_key"] != "payment from example housemate" for q in reports.review_queue(conn))
    assert [q["merchant_key"] for q in reports.review_queue(conn)] == ["premium plan fee"]   # zero row ignored
    tx = {r["id"]: r for r in reports.transactions(conn)["rows"]}
    assert tx[hm]["split"][0] == {"line": 1, "category_id": rent, "amount_cents": 65000, "note": "her half"}
    assert tx[ids["Example Landlord"]]["split"] is None
    assert reports.transactions(conn, category_id=dep)["total"] == 1
    assert reports.transactions(conn, uncategorized=True)["total"] == 2  # fee row + zero row (listed, not counted)
    rules.apply(conn)                                                    # rules never touch a split row
    assert conn.execute("SELECT count(*) FROM splits").fetchone()[0] == 2


def test_removing_a_split_and_filing_over_it(setup):
    conn, rent, dep, ids = setup
    hm = ids["Payment from Example Housemate"]
    rules.set_split(conn, hm, [{"category_id": rent, "amount_cents": 65000}, {"category_id": dep, "amount_cents": 37666}])
    assert rules.set_split(conn, hm, [])["split"] is None
    assert conn.execute("SELECT count(*) FROM split_templates").fetchone()[0] == 0
    assert conn.execute("SELECT category_source FROM transactions WHERE id=?", (hm,)).fetchone()[0] == "none"
    rules.set_split(conn, hm, [{"category_id": rent, "amount_cents": 65000}, {"category_id": dep, "amount_cents": 37666}],
                    remember=False)
    rules.set_category(conn, hm, rent, remember=False)                   # filing to one category un-splits
    assert conn.execute("SELECT count(*) FROM splits").fetchone()[0] == 0


def test_template_applies_on_same_amount_only(setup):
    conn, rent, dep, ids = setup
    rules.set_split(conn, ids["Payment from Example Housemate"],
                    [{"category_id": rent, "amount_cents": 65000}, {"category_id": dep, "amount_cents": 37666}])
    nxt = HEAD + ("Transfer,Savings,2026-12-12 09:00:00,2026-12-12 09:00:00,Payment from Example Housemate,1026.66,0.00,EUR,COMPLETED,9.00\n"
                  "Transfer,Savings,2027-01-12 09:00:00,2027-01-12 09:00:00,Payment from Example Housemate,650.00,0.00,EUR,COMPLETED,9.00\n")
    out = importer.import_csv(conn, nxt, "s2.csv", "chat", today=date(2027, 1, 13))
    assert out["auto_filed"] == 1
    rows = {r["date"]: r for r in reports.transactions(conn, q="Housemate")["rows"]}
    assert rows["2026-12-12"]["split"] is not None and rows["2026-12-12"]["category_source"] == "rule"
    assert rows["2027-01-12"]["split"] is None and rows["2027-01-12"]["category_id"] is None   # different amount: review
    assert [q["merchant_key"] for q in reports.review_queue(conn)][0] == "payment from example housemate"


def test_merge_moves_split_lines_and_templates(setup):
    conn, rent, dep, ids = setup
    dep2 = catalog.create_category(conn, {"name": "Deposits", "kind": "transfer"})["id"]
    rules.set_split(conn, ids["Payment from Example Housemate"],
                    [{"category_id": rent, "amount_cents": 65000}, {"category_id": dep, "amount_cents": 37666}])
    catalog.merge_category(conn, dep, dep2)
    assert conn.execute("SELECT category_id FROM splits WHERE line=2").fetchone()[0] == dep2
    assert f'"category_id": {dep2}' in conn.execute("SELECT lines_json FROM split_templates").fetchone()[0]


def test_deleting_the_transaction_cascades(setup):
    conn, rent, dep, ids = setup
    hm = ids["Payment from Example Housemate"]
    rules.set_split(conn, hm, [{"category_id": rent, "amount_cents": 65000}, {"category_id": dep, "amount_cents": 37666}])
    conn.execute("DELETE FROM transactions WHERE id=?", (hm,))
    assert conn.execute("SELECT count(*) FROM splits").fetchone()[0] == 0
