from paycycle import rules, catalog


def _tx(conn, tid, desc, cents=-1000):
    from paycycle.merchants import merchant_key
    conn.execute("INSERT INTO transactions(id, product, started_at, date, description, merchant_key, amount_cents, currency, state, created_at)"
                 " VALUES (?, 'Current', '2026-11-11 10:00:00', '2026-11-11', ?, ?, ?, 'EUR', 'COMPLETED', 'x')",
                 (tid, desc, merchant_key(desc), cents))


def test_pick_order():
    rs = [rules.Rule(1, "contains", "quickbite", 5), rules.Rule(2, "starts_with", "cash withdrawal", 6), rules.Rule(3, "merchant", "quickbite", 7)]
    assert rules.pick(rs, "quickbite").category_id == 7                     # exact merchant beats contains
    assert rules.pick(rs, "cash withdrawal at x").category_id == 6
    assert rules.pick(rs, "via quickbite city").category_id == 5
    assert rules.pick(rs, "corner grocer") is None


def test_learning_files_the_rest_but_never_user_choices(conn):
    food = catalog.create_category(conn, {"name": "Eating out"})["id"]
    fun = catalog.create_category(conn, {"name": "Fun"})["id"]
    for i in range(3):
        _tx(conn, f"t{i}", "QuickBite")
    rules.set_category(conn, "t2", fun, remember=False)               # a deliberate one-off
    out = rules.set_category(conn, "t0", food, remember=True)
    assert out["also_filed"] == 1
    cats = dict(conn.execute("SELECT id, category_id FROM transactions").fetchall())
    assert cats == {"t0": food, "t1": food, "t2": fun}
    _tx(conn, "t3", "QUICKBITE")                                           # a new import gets the remembered category
    assert rules.apply(conn, ids=["t3"]) == 1
    assert conn.execute("SELECT category_id, category_source FROM transactions WHERE id='t3'").fetchone()[:] == (food, "rule")


def test_deleting_a_rule_unfiles_rule_rows_only(conn):
    food = catalog.create_category(conn, {"name": "Eating out"})["id"]
    _tx(conn, "a", "QuickBite"); _tx(conn, "b", "QuickBite")
    rules.set_category(conn, "a", food)
    rid = conn.execute("SELECT id FROM rules").fetchone()[0]
    rules.delete_rule(conn, rid)
    rows = dict(conn.execute("SELECT id, category_source FROM transactions").fetchall())
    assert rows == {"a": "user", "b": "none"}


# --- edge cases ----------------------------------------------------------------------------------

def test_unfiling_and_bad_category(conn):
    import pytest
    food = catalog.create_category(conn, {"name": "Eating out"})["id"]
    _tx(conn, "a", "QuickBite")
    rules.set_category(conn, "a", food, remember=False)
    rules.set_category(conn, "a", None)
    assert conn.execute("SELECT category_id, category_source FROM transactions").fetchone()[:] == (None, "none")
    with pytest.raises(ValueError):
        rules.set_category(conn, "a", 9999)
    with pytest.raises(LookupError):
        rules.set_category(conn, "nope", food)


def test_bulk_is_one_transaction(conn):
    import pytest
    food = catalog.create_category(conn, {"name": "Eating out"})["id"]
    _tx(conn, "a", "QuickBite"); _tx(conn, "b", "Corner Grocer"); _tx(conn, "c", "Corner Grocer")
    out = rules.set_category_bulk(conn, ["a", "b"], food, remember=False)
    assert out["updated"] == 2
    assert conn.execute("SELECT count(*) FROM rules").fetchone()[0] == 0
    with pytest.raises(LookupError):
        rules.set_category_bulk(conn, ["c", "missing"], food)
    assert conn.execute("SELECT category_source FROM transactions WHERE id='c'").fetchone()[0] == "none"   # rolled back


def test_file_merchant_and_rule_order_by_length(conn):
    a = catalog.create_category(conn, {"name": "A"})["id"]
    b = catalog.create_category(conn, {"name": "B"})["id"]
    _tx(conn, "x", "Cash withdrawal at City Bank 123456")
    rules.upsert_rule(conn, "starts_with", "cash", a, "user")
    rules.upsert_rule(conn, "starts_with", "cash withdrawal", b, "user")
    rules.apply(conn)
    assert conn.execute("SELECT category_id FROM transactions").fetchone()[0] == b
    _tx(conn, "w1", "QuickBite"); _tx(conn, "w2", "QuickBite")
    assert rules.file_merchant(conn, "quickbite", a)["filed"] == 2
