import json

import pytest
from paycycle import catalog, cli
from conftest import FIXTURES

SAMPLE = str(FIXTURES / "revolut_sample.csv")


def test_import_prints_summary_line(conn, capsys):
    assert cli.main(["import", SAMPLE]) == 0
    assert "8 new" in capsys.readouterr().out


def test_file_by_category_name_and_unknown_name(conn, capsys):
    cli.main(["import", SAMPLE])
    catalog.create_category(conn, {"name": "Eating out"})
    catalog.create_category(conn, {"name": "Eating in"})
    capsys.readouterr()
    assert cli.main(["file", "quickbite", "eating OUT"]) == 0
    assert "Filed 2 payments" in capsys.readouterr().out
    assert cli.main(["file", "quickbite", "Eatin"]) == 2
    err = capsys.readouterr().err
    assert "Eating out" in err and "Eating in" in err


def test_summary_review_transactions_json(conn, capsys):
    cli.main(["import", SAMPLE])
    capsys.readouterr()
    assert cli.main(["summary", "--cycle", "2026-11-10", "--json"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["cycle"]["start"] == "2026-11-10" and s["totals"]["spent"] > 0
    assert cli.main(["--json", "review"]) == 0
    assert {r["merchant_key"] for r in json.loads(capsys.readouterr().out)} >= {"quickbite", "corner grocer"}
    assert cli.main(["summary", "--cycle", "2026-11-10"]) == 0
    assert "10 Nov – 9 Dec 2026" in capsys.readouterr().out
    assert cli.main(["transactions", "--cycle", "2026-11-10", "--q", "quickbite"]) == 0
    out = capsys.readouterr().out
    assert out.count("QuickBite") == 2 and "2 of 2 shown" in out
    assert cli.main(["transactions", "--category", "Nope"]) == 2
    assert cli.main(["summary", "--cycle", "soon"]) == 2


def test_categories_recurring_goals_digest_backup(conn, capsys, tmp_path):
    cli.main(["import", SAMPLE])
    g = catalog.create_group(conn, {"name": "Food"})
    c = catalog.create_category(conn, {"name": "Eating out", "group_id": g["id"], "rollover": True})
    catalog.create_category(conn, {"name": "Salary", "kind": "income"})
    catalog.set_plan(conn, "2026-11-10", [{"category_id": c["id"], "amount_cents": 10000}])
    capsys.readouterr()
    assert cli.main(["categories"]) == 0
    out = capsys.readouterr().out
    assert "Food" in out and "Salary [income]" in out and "rollover" in out
    assert cli.main(["recurring"]) == 0
    assert "Tracked:" in capsys.readouterr().out
    assert cli.main(["goals"]) == 0
    assert capsys.readouterr().out.strip() == "No goals yet."
    assert cli.main(["goals", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert cli.main(["digest"]) == 0
    assert capsys.readouterr().out.startswith("Budget week")
    assert cli.main(["digest", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["text"].startswith("Budget week")
    assert cli.main(["backup"]) == 0
    assert "backups/budget-" in capsys.readouterr().out


def test_summary_labels_total_spending_and_budget_spending_separately(conn, capsys):
    cli.main(["import", SAMPLE])
    cat = catalog.create_category(conn, {"name": "Eating out"})["id"]
    cli.main(["file", "quickbite", "Eating out"])
    catalog.set_plan(conn, "2026-11-10", [{"category_id": cat, "amount_cents": 10000}])
    capsys.readouterr()
    assert cli.main(["summary", "--cycle", "2026-11-10"]) == 0
    out = capsys.readouterr().out
    assert "Total spent €352.44" in out
    assert "€47 spent in budgeted categories" in out
    assert "€305.44 spent outside budgets" in out
    assert "€53 left in budgets" in out


def test_import_errors(conn, capsys, tmp_path):
    bad = tmp_path / "x.csv"
    bad.write_text("Date,Amount\n2026-01-01,5\n")
    assert cli.main(["import", str(bad)]) == 1
    assert "Started Date" in capsys.readouterr().err
    assert cli.main(["import", str(tmp_path / "missing.csv")]) == 2
    with pytest.raises(SystemExit):
        cli.main(["frobnicate"])
