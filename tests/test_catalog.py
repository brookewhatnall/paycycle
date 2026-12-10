import pytest
from paycycle import catalog, db

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50


def test_group_category_tree_and_validation(conn):
    g = catalog.create_group(conn, {"name": "Food", "colour": "#f5b454", "icon": "🍜"})
    c = catalog.create_category(conn, {"name": "Groceries", "group_id": g["id"], "colour": "#22aa66", "icon": "🛒", "kind": "expense"})
    tree = catalog.list_tree(conn)
    assert tree["groups"][0]["categories"][0]["name"] == "Groceries"
    with pytest.raises(ValueError):
        catalog.create_category(conn, {"name": "groceries"})          # duplicate, case-insensitive
    with pytest.raises(ValueError):
        catalog.update_category(conn, c["id"], {"colour": "red"})
    with pytest.raises(ValueError):
        catalog.create_category(conn, {"name": "X", "kind": "fun"})


def test_logo_png_only(conn):
    c = catalog.create_category(conn, {"name": "StreamFlix"})
    catalog.set_logo(conn, c["id"], PNG)
    assert catalog.get_logo(conn, c["id"])[1] == "image/png"
    with pytest.raises(ValueError):
        catalog.set_logo(conn, c["id"], b"<svg onload=alert(1)>")


def test_plan_carries_forward_without_rewriting_history(conn):
    c = catalog.create_category(conn, {"name": "Groceries"})
    catalog.set_plan(conn, "2026-10-10", [{"category_id": c["id"], "amount_cents": 30000}], income_cents=240000)
    catalog.set_plan(conn, "2026-12-10", [{"category_id": c["id"], "amount_cents": 32000}])
    assert catalog.effective_plan(conn, "2026-11-10") == {c["id"]: 30000}
    assert catalog.effective_plan(conn, "2027-01-10") == {c["id"]: 32000}
    assert catalog.effective_income(conn, "2026-12-10") == 240000


def test_merge_moves_everything(conn):
    a = catalog.create_category(conn, {"name": "Coffee"}); b = catalog.create_category(conn, {"name": "Eating out"})
    conn.execute("INSERT INTO transactions(id, product, started_at, date, description, merchant_key, amount_cents, currency, state, category_id, category_source, created_at)"
                 " VALUES ('t','Current','2026-11-11 10:00:00','2026-11-11','Cafe','cafe',-300,'EUR','COMPLETED',?, 'user','x')", (a["id"],))
    catalog.merge_category(conn, a["id"], b["id"])
    assert conn.execute("SELECT category_id FROM transactions").fetchone()[0] == b["id"]
    assert conn.execute("SELECT archived FROM categories WHERE id=?", (a["id"],)).fetchone()[0] == 1


# --- edge cases ----------------------------------------------------------------------------------

def test_more_validation(conn):
    g = catalog.create_group(conn, {"name": "Food"})
    with pytest.raises(ValueError):
        catalog.create_group(conn, {"name": " food "})
    with pytest.raises(ValueError):
        catalog.create_category(conn, {"name": "x" * 41})
    with pytest.raises(ValueError):
        catalog.create_category(conn, {"name": "Y", "icon": "123456789"})
    with pytest.raises(ValueError):
        catalog.create_category(conn, {"name": "Y", "group_id": 999})
    catalog.archive_group(conn, g["id"])
    with pytest.raises(ValueError):
        catalog.create_category(conn, {"name": "Y", "group_id": g["id"]})   # archived group
    with pytest.raises(LookupError):
        catalog.update_category(conn, 999, {"name": "Z"})
    with pytest.raises(ValueError):
        catalog.set_plan(conn, "2026-11-11", [])                           # not a cycle start
    c = catalog.create_category(conn, {"name": "Rent"})
    with pytest.raises(ValueError):
        catalog.set_plan(conn, "2026-11-10", [{"category_id": c["id"], "amount_cents": -1}])
    with pytest.raises(ValueError):
        catalog.set_plan(conn, "2026-11-10", [{"category_id": c["id"], "amount_cents": 1.5}])


def test_logo_formats_and_size(conn):
    c = catalog.create_category(conn, {"name": "StreamFlix"})
    catalog.set_logo(conn, c["id"], b"\xff\xd8\xff\xe0" + b"0" * 20)
    assert catalog.get_logo(conn, c["id"])[1] == "image/jpeg"
    catalog.set_logo(conn, c["id"], b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"0" * 20)
    assert catalog.get_logo(conn, c["id"])[1] == "image/webp"
    with pytest.raises(ValueError):
        catalog.set_logo(conn, c["id"], PNG + b"0" * 256 * 1024)
    assert catalog.list_tree(conn)["ungrouped"][0]["has_logo"] is True
    catalog.clear_logo(conn, c["id"])
    assert catalog.get_logo(conn, c["id"]) is None


def test_archive_group_moves_categories_and_tree_hides_archived(conn):
    g = catalog.create_group(conn, {"name": "Food"})
    c = catalog.create_category(conn, {"name": "Groceries", "group_id": g["id"]})
    catalog.archive_group(conn, g["id"])
    tree = catalog.list_tree(conn)
    assert tree["groups"] == [] and tree["ungrouped"][0]["id"] == c["id"]
    catalog.archive_category(conn, c["id"])
    assert catalog.list_tree(conn)["ungrouped"] == []
    assert len(catalog.list_tree(conn, include_archived=True)["ungrouped"]) == 1


def test_move_swaps_with_neighbour(conn):
    g = catalog.create_group(conn, {"name": "Food"})
    ids = [catalog.create_category(conn, {"name": n, "group_id": g["id"]})["id"] for n in ("A", "B", "C")]
    catalog.move(conn, "categories", ids[2], "up")
    names = [c["name"] for c in catalog.list_tree(conn)["groups"][0]["categories"]]
    assert names == ["A", "C", "B"]
    catalog.move(conn, "categories", ids[0], "up")                       # already first: no-op
    assert [c["name"] for c in catalog.list_tree(conn)["groups"][0]["categories"]] == ["A", "C", "B"]
    g2 = catalog.create_group(conn, {"name": "Home"})
    catalog.move(conn, "groups", g2["id"], "up")
    assert [x["name"] for x in catalog.list_tree(conn)["groups"]] == ["Home", "Food"]


def test_merge_keeps_effective_budget_total(conn):
    a = catalog.create_category(conn, {"name": "Coffee"}); b = catalog.create_category(conn, {"name": "Eating out"})
    catalog.set_plan(conn, "2026-10-10", [{"category_id": a["id"], "amount_cents": 2000}, {"category_id": b["id"], "amount_cents": 10000}])
    catalog.set_plan(conn, "2026-11-10", [{"category_id": b["id"], "amount_cents": 12000}])
    catalog.merge_category(conn, a["id"], b["id"])
    assert catalog.effective_plan(conn, "2026-10-10") == {b["id"]: 12000}
    assert catalog.effective_plan(conn, "2026-12-10") == {b["id"]: 14000}
    with pytest.raises(ValueError):
        catalog.merge_category(conn, b["id"], b["id"])


def test_income_defaults_to_meta(conn):
    assert catalog.effective_income(conn, "2026-12-10") == 0
    db.set_meta(conn, "default_income_cents", "240000")
    assert catalog.effective_income(conn, "2026-12-10") == 240000
