import pytest
from paycycle import importer, catalog, rules
from paycycle.revolut import RevolutFormatError
from conftest import FIXTURES

TEXT = (FIXTURES / "revolut_sample.csv").read_text()


def test_import_then_reimport_is_idempotent(conn):
    a = importer.import_csv(conn, TEXT, filename="s.csv", via="tab")
    assert (a["new"], a["updated"], a["skipped"]) == (8, 0, 1)
    b = importer.import_csv(conn, TEXT, filename="s.csv", via="chat")
    assert (b["new"], b["updated"]) == (0, 0)
    assert conn.execute("SELECT count(*) FROM transactions").fetchone()[0] == 8


def test_pending_becomes_completed(conn):
    importer.import_csv(conn, TEXT, filename="s.csv", via="tab")
    done = TEXT.replace(",,Corner Grocer,-41.20,0.00,EUR,PENDING,", ",2026-11-13 08:00:00,Corner Grocer,-41.20,0.00,EUR,COMPLETED,2120.00")
    out = importer.import_csv(conn, done, filename="s2.csv", via="tab")
    assert out["updated"] == 1
    assert conn.execute("SELECT state FROM transactions WHERE description='Corner Grocer'").fetchone()[0] == "COMPLETED"


def test_remembered_merchants_are_filed_on_import(conn):
    cat = catalog.create_category(conn, {"name": "Streaming"})["id"]
    rules.upsert_rule(conn, "merchant", "StreamFlix.com", cat, "user")
    out = importer.import_csv(conn, TEXT, filename="s.csv", via="tab")
    assert out["auto_filed"] == 1
    assert out["uncategorized"] == 6       # 8 rows minus StreamFlix minus the Savings-product row (never counted, not queued)


def test_backup_made_before_import(conn, tmp_path):
    importer.import_csv(conn, TEXT, filename="s.csv", via="tab")
    assert list((tmp_path / "backups").glob("budget-*.db"))


# --- edge cases ----------------------------------------------------------------------------------

def test_bad_file_writes_nothing(conn, tmp_path):
    with pytest.raises(RevolutFormatError):
        importer.import_csv(conn, "a,b\n1,2\n", filename="x.csv", via="tab")
    with pytest.raises(ValueError):
        importer.import_csv(conn, TEXT, filename="x.csv", via="email")
    assert conn.execute("SELECT count(*) FROM imports").fetchone()[0] == 0
    assert not list((tmp_path / "backups").glob("budget-*.db"))


def test_reimport_keeps_user_filing_and_records_history(conn):
    importer.import_csv(conn, TEXT, filename="s.csv", via="tab")
    cat = catalog.create_category(conn, {"name": "Groceries"})["id"]
    tid = conn.execute("SELECT id FROM transactions WHERE description='Corner Grocer'").fetchone()[0]
    rules.set_category(conn, tid, cat)
    importer.import_csv(conn, TEXT.replace("PENDING", "COMPLETED"), filename="s2.csv", via="chat")
    assert conn.execute("SELECT category_id, category_source FROM transactions WHERE id=?", (tid,)).fetchone()[:] == (cat, "user")
    hist = importer.list_imports(conn)
    assert [h["via"] for h in hist] == ["chat", "tab"] and hist[0]["rows_updated"] == 1
