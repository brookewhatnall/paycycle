import base64

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from paycycle import api
from conftest import FIXTURES

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50


@pytest.fixture()
def client(conn):
    app = FastAPI(); app.include_router(api.router)
    return TestClient(app)


def test_import_summary_and_learning_flow(client):
    r = client.post("/api/budget/import", json={"filename": "s.csv", "text": (FIXTURES / "revolut_sample.csv").read_text()})
    assert r.status_code == 200 and r.json()["new"] == 8
    cat = client.post("/api/budget/categories", json={"name": "Eating out", "colour": "#ff8800", "icon": "🍔"}).json()["id"]
    q = client.get("/api/budget/review").json()["rows"]
    quickbite = next(x for x in q if x["merchant_key"] == "quickbite")
    assert quickbite["count"] == 2
    assert client.post("/api/budget/review", json={"merchant_key": "quickbite", "category_id": cat}).json()["filed"] == 2
    s = client.get("/api/budget/summary?cycle=2026-11-10").json()
    assert s["ungrouped"][0]["spent"] == 4700


def test_errors(client):
    assert client.post("/api/budget/import", json={"filename": "x.csv", "text": "a,b\n1,2\n"}).status_code == 422
    assert client.post("/api/budget/categories", json={"name": ""}).status_code == 400
    assert client.patch("/api/budget/transactions/nope", json={"category_id": None}).status_code == 404
    assert client.get("/api/budget/categories/999/logo").status_code == 404


# --- edge cases ----------------------------------------------------------------------------------

def _import(client):
    return client.post("/api/budget/import", json={"filename": "s.csv", "text": (FIXTURES / "revolut_sample.csv").read_text()}).json()


def test_error_shape_and_bad_bodies(client):
    r = client.post("/api/budget/categories", content=b"not json", headers={"content-type": "application/json"})
    assert r.status_code == 400 and r.json() == {"ok": False, "error": "expected a JSON body"}
    assert client.post("/api/budget/categories", json=[1, 2]).status_code == 400
    assert client.post("/api/budget/import", json={"text": ""}).status_code == 400
    assert client.get("/api/budget/summary?cycle=garbage").status_code == 400
    assert client.get("/api/budget/trends?n=99").status_code == 400
    assert client.get("/api/budget/transactions?limit=abc").status_code == 400
    assert client.patch("/api/budget/groups/999", json={"name": "x"}).status_code == 404


def test_transactions_patch_note_bulk_and_split(client):
    _import(client)
    eat = client.post("/api/budget/categories", json={"name": "Eating out"}).json()["id"]
    other = client.post("/api/budget/categories", json={"name": "Other"}).json()["id"]
    rows = client.get("/api/budget/transactions?cycle=2026-11-10").json()["rows"]
    by = {r["description"]: r for r in rows if r["product"] == "Current"}
    quickbite = [r["id"] for r in rows if r["description"] == "QuickBite"]
    r = client.patch(f"/api/budget/transactions/{quickbite[0]}", json={"category_id": eat})
    assert r.json()["ok"] is True and r.json()["also_filed"] == 1
    r = client.patch(f"/api/budget/transactions/{quickbite[0]}", json={"note": "team lunch"})
    assert r.json()["note"] == "team lunch"
    assert client.patch(f"/api/budget/transactions/{quickbite[0]}", json={"note": "x" * 201}).status_code == 400
    assert client.patch(f"/api/budget/transactions/{quickbite[0]}", json={}).status_code == 400
    assert client.patch(f"/api/budget/transactions/{quickbite[0]}", json={"category_id": eat, "remember": "yes"}).status_code == 400
    b = client.post("/api/budget/transactions/bulk", json={"ids": [by["Corner Grocer"]["id"], by["StreamFlix.com"]["id"]], "category_id": other})
    assert b.json()["updated"] == 2
    assert client.post("/api/budget/transactions/bulk", json={"ids": [], "category_id": other}).status_code == 400
    nf = by["StreamFlix.com"]["id"]
    sp = client.put(f"/api/budget/transactions/{nf}/split",
                    json={"lines": [{"category_id": eat, "amount_cents": -1000}, {"category_id": other, "amount_cents": -399, "note": "x"}]})
    assert sp.status_code == 200 and len(sp.json()["split"]) == 2
    bad = client.put(f"/api/budget/transactions/{nf}/split",
                     json={"lines": [{"category_id": eat, "amount_cents": -1000}, {"category_id": other, "amount_cents": -1}]})
    assert bad.status_code == 400 and "add up" in bad.json()["error"]
    row = next(r for r in client.get("/api/budget/transactions?q=StreamFlix").json()["rows"])
    assert row["split"][1]["note"] == "x"
    assert client.delete(f"/api/budget/transactions/{nf}/split").json()["split"] is None


def test_catalog_groups_categories_logo_routes(client):
    g = client.post("/api/budget/groups", json={"name": "Food", "colour": "#f5b454"}).json()
    g2 = client.post("/api/budget/groups", json={"name": "Home"}).json()
    assert client.post(f"/api/budget/groups/{g2['id']}/move", json={"direction": "up"}).json()["sort"] == 0
    assert client.patch(f"/api/budget/groups/{g['id']}", json={"icon": "🍜"}).json()["icon"] == "🍜"
    a = client.post("/api/budget/categories", json={"name": "Coffee", "group_id": g["id"]}).json()
    b = client.post("/api/budget/categories", json={"name": "Eating out", "group_id": g["id"], "rollover": True}).json()
    assert b["rollover"] is True
    assert client.post(f"/api/budget/categories/{b['id']}/move", json={"direction": "up"}).status_code == 200
    assert client.post(f"/api/budget/categories/{b['id']}/move", json={"direction": "sideways"}).status_code == 400
    url = "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert client.put(f"/api/budget/categories/{a['id']}/logo", json={"data_url": url}).json()["has_logo"] is True
    got = client.get(f"/api/budget/categories/{a['id']}/logo")
    assert got.status_code == 200 and got.headers["content-type"] == "image/png" and got.content == PNG
    assert got.headers["x-content-type-options"] == "nosniff"
    svg = "data:image/svg+xml;base64," + base64.b64encode(b"<svg onload=alert(1)>").decode()
    assert client.put(f"/api/budget/categories/{a['id']}/logo", json={"data_url": svg}).status_code == 400
    assert client.put(f"/api/budget/categories/{a['id']}/logo", json={"data_url": "data:,@@@"}).status_code == 400
    assert client.delete(f"/api/budget/categories/{a['id']}/logo").json()["has_logo"] is False
    assert client.post(f"/api/budget/categories/{a['id']}/merge", json={"into": b["id"]}).json()["id"] == b["id"]
    tree = client.get("/api/budget/catalog").json()
    assert [c["name"] for c in tree["groups"][1]["categories"]] == ["Eating out"]
    assert len(client.get("/api/budget/catalog?archived=1").json()["groups"][1]["categories"]) == 2
    assert client.post(f"/api/budget/groups/{g['id']}/archive").json()["archived"] is True
    assert client.post(f"/api/budget/categories/{b['id']}/archive").json()["archived"] is True


def test_plan_rules_recurring_settings_imports(client):
    _import(client)
    c = client.post("/api/budget/categories", json={"name": "Streaming"}).json()["id"]
    r = client.put("/api/budget/plan", json={"cycle": "2026-11-10", "income_cents": 200000,
                                             "items": [{"category_id": c, "amount_cents": 1500}]})
    assert r.json()["items"] == {str(c): 1500} and r.json()["income_cents"] == 200000
    assert client.put("/api/budget/plan", json={"cycle": "2026-11-11", "items": []}).status_code == 400
    got = client.get("/api/budget/plan?cycle=2026-12-10").json()
    assert got["items"] == {str(c): 1500} and got["cycle"] == "2026-12-10"
    assert got["available"][str(c)] == {"planned": 1500, "carried_in": 0, "available": 1500}
    rr = client.post("/api/budget/rules", json={"match_type": "contains", "pattern": "streamflix", "category_id": c}).json()
    assert rr["filed"] == 1
    rules = client.get("/api/budget/rules").json()["rows"]
    assert rules[0]["files_now"] == 1 and rules[0]["category_name"] == "Streaming" and rules[0]["origin"] == "user"
    assert client.delete(f"/api/budget/rules/{rr['id']}").status_code == 200
    assert client.delete(f"/api/budget/rules/{rr['id']}").status_code == 404
    nf = next(r for r in client.get("/api/budget/transactions?q=StreamFlix").json()["rows"])
    t = client.post("/api/budget/recurring/track", json={"transaction_id": nf["id"], "cadence_days": 30, "kind": "subscription"})
    assert t.json()["status"] == "confirmed"
    assert client.get("/api/budget/recurring").json()["rows"][0]["merchant_key"] == "streamflix com"
    assert client.patch("/api/budget/recurring/streamflix com", json={"status": "dismissed"}).json()["status"] == "dismissed"
    assert client.get("/api/budget/recurring").json()["dismissed"][0]["merchant_key"] == "streamflix com"
    assert client.patch("/api/budget/recurring/nope", json={"status": "dismissed"}).status_code == 404
    s = client.get("/api/budget/settings").json()
    assert s["cycle_start_day"] == 10 and s["counted_products"] == "Current" and s["default_income_cents"] == 0
    assert client.patch("/api/budget/settings", json={"cycle_start_day": 29}).status_code == 400
    assert client.patch("/api/budget/settings", json={"counted_products": " , "}).status_code == 400
    assert client.patch("/api/budget/settings", json={"counted_products": "Current, Savings"}).json()["counted_products"] == "Current,Savings"
    assert client.get("/api/budget/imports").json()["rows"][0]["rows_new"] == 8


def test_goals_products_trends_digest(client):
    _import(client)
    sav = client.post("/api/budget/categories", json={"name": "Savings", "kind": "savings"}).json()["id"]
    g = client.post("/api/budget/goals", json={"name": "Emergency", "target_cents": 400000, "category_id": sav})
    assert g.status_code == 200 and g.json()["saved_cents"] == 0
    gid = g.json()["id"]
    assert client.patch(f"/api/budget/goals/{gid}", json={"start_cents": 1000}).json()["saved_cents"] == 1000
    assert client.post("/api/budget/goals", json={"name": "Bad", "target_cents": 5, "category_id": sav, "product": "Savings"}).status_code == 400
    assert client.get("/api/budget/goals").json()["rows"][0]["name"] == "Emergency"
    assert client.get("/api/budget/summary").json()["goals"][0]["id"] == gid
    assert client.post(f"/api/budget/goals/{gid}/archive").json()["archived"] is True
    assert client.get("/api/budget/goals").json()["rows"] == []
    prods = {p["product"]: p for p in client.get("/api/budget/products").json()["rows"]}
    assert prods["Savings"]["last_balance_cents"] == 20000 and prods["Savings"]["counted"] is False
    tr = client.get("/api/budget/trends?n=3").json()["cycles"]
    assert len(tr) == 3
    d = client.get("/api/budget/digest").json()
    assert d["text"].startswith("Budget week")
