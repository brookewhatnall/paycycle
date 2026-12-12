"""`paycycle demo`: synthetic data through the real import path."""
import json
from datetime import date

import pytest

from paycycle import cli, db, demo, goals, recurring, reports

TODAY = date(2026, 12, 10)


@pytest.fixture()
def demo_db(tmp_path, monkeypatch):
    path = tmp_path / "demo.db"
    monkeypatch.setenv("PAYCYCLE_DB", str(path))
    out = demo.create(path, today=TODAY)
    c = db.connect(path)
    yield c, out
    c.close()


def test_pick_payday_puts_today_two_thirds_in():
    for d in (date(2026, 12, 10), date(2026, 2, 28), date(2027, 1, 1), date(2026, 7, 19)):
        sd = demo.pick_payday(d)
        assert 1 <= sd <= 28
        assert 15 <= reports.cycle_day(d, reports.cycle_start(d, sd)) <= 22


def test_demo_has_everything_the_screens_show(demo_db):
    c, out = demo_db
    assert out["transactions"] > 200 and out["payday"] == demo.pick_payday(TODAY)
    assert db.get_meta(c, "cycle_start_day") == str(out["payday"])
    s = reports.summary(c, None, today=TODAY)
    assert s["cycle"]["is_current"] and 15 <= s["cycle"]["day"] <= 22
    assert s["totals"]["spent"] > 0 and s["totals"]["budgeted"] > 0 and s["totals"]["income"] == demo.INCOME
    assert len(s["groups"]) >= 5 and all(g["icon"] for g in s["groups"])
    assert any(cat["carried_in"] for g in s["groups"] for cat in g["categories"])      # rollover in action
    assert s["totals"]["non_eur_count"] >= 1
    # the review queue has the new merchants of this cycle
    keys = {r["merchant_key"] for r in reports.review_queue(c)}
    assert {"kiosk 24", "bookshop lumen"} <= keys and out["to_review"] == len(keys)
    # every housemate payment is split, the newest one by the remembered template
    rows = reports.transactions(c, q="Housemate", limit=50)["rows"]
    assert rows and all(r["split"] for r in rows)
    assert rows[0]["category_source"] == "rule"
    # recurring: confirmed bills plus a suggestion
    rec = recurring.list_all(c)["rows"]
    assert {"streamflix", "harbour lettings"} <= {r["merchant_key"] for r in rec if r["status"] == "confirmed"}
    assert any(r["status"] == "detected" for r in rec)
    # goals: product balance, savings category, by hand
    g = {x["name"]: x for x in goals.list_goals(c, TODAY)}
    assert g["Rainy-day fund"]["saved_cents"] > 0 and g["Trip to Lisbon"]["saved_cents"] > 0
    assert g["New laptop"]["saved_cents"] == 350_00
    assert c.execute("SELECT count(*) FROM categories WHERE logo IS NOT NULL").fetchone()[0] == 1
    assert len(reports.transactions(c, limit=1)["rows"]) == 1


def test_demo_is_deterministic(tmp_path, monkeypatch):
    a, b = tmp_path / "a.db", tmp_path / "b.db"
    monkeypatch.setenv("PAYCYCLE_DB", str(a))
    demo.create(a, today=TODAY, payday=10)
    demo.create(b, today=TODAY, payday=10)
    q = "SELECT id, amount_cents, category_id FROM transactions ORDER BY id"
    assert db.connect(a).execute(q).fetchall() == db.connect(b).execute(q).fetchall()


def test_demo_refuses_to_overwrite_without_force(tmp_path, monkeypatch, capsys):
    path = tmp_path / "x.db"
    monkeypatch.setenv("PAYCYCLE_DB", str(path))
    assert cli.main(["demo", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["path"] == str(path) and out["transactions"] > 200
    assert cli.main(["demo"]) == 2
    assert "--force" in capsys.readouterr().err
    assert cli.main(["demo", "--force", "--payday", "10"]) == 0
    assert db.get_meta(db.connect(path), "cycle_start_day") == "10"
    with pytest.raises(ValueError):
        demo.create(path, force=True, payday=31)


def test_demo_ignores_configured_db_and_creates_no_backups(tmp_path, monkeypatch):
    other = tmp_path / "real" / "paycycle.db"
    monkeypatch.setenv("PAYCYCLE_DB", str(other))
    demo.create(tmp_path / "demo.db", today=TODAY)
    assert not other.parent.exists()
    assert not (tmp_path / "backups").exists()
    assert db.default_path() == other                  # env unchanged


def test_logo_is_a_valid_png():
    png = demo._logo_png()
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and png.endswith(b"IEND\xaeB`\x82")
