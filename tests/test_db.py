import sqlite3
from contextlib import closing

import pytest

from paycycle import db


def test_schema_created_and_idempotent(tmp_path):
    p = tmp_path / "b.db"
    c = db.connect(p); c.close()
    c = db.connect(p)
    names = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
    assert {"meta", "groups", "categories", "transactions", "rules", "plan", "plan_income", "recurring", "imports"} <= names
    assert db.get_meta(c, "cycle_start_day") == "10"
    assert db.get_meta(c, "counted_products") == "Current"


def test_backup_keeps_last_20(tmp_path):
    p = tmp_path / "b.db"
    c = db.connect(p)
    for _ in range(23):
        db.backup(c, p)
    assert len(list((tmp_path / "backups").glob("budget-*.db"))) == 20


def test_backup_uses_connected_database_not_environment(tmp_path, monkeypatch):
    source = tmp_path / "connected" / "working.db"
    wrong = tmp_path / "configured" / "wrong.db"
    with closing(db.connect(wrong)) as other, closing(db.connect(source)) as conn:
        db.set_meta(other, "marker", "wrong data")
        db.set_meta(conn, "marker", "snapshot data")
        monkeypatch.setenv("PAYCYCLE_DB", str(wrong))
        out = db.backup(conn)
    assert out.parent == source.parent / "backups"
    assert not (wrong.parent / "backups").exists()
    with closing(sqlite3.connect(out)) as snapshot:
        assert db.get_meta(snapshot, "marker") == "snapshot data"


def test_backup_explicit_path_controls_destination_only(tmp_path):
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE TABLE fixture (value TEXT)")
        conn.execute("INSERT INTO fixture VALUES ('snapshot data')")
        conn.commit()
        out = db.backup(conn, str(tmp_path / "chosen.db"))
    assert out.parent == tmp_path / "backups"
    assert not (tmp_path / "chosen.db").exists()
    with closing(sqlite3.connect(out)) as snapshot:
        assert snapshot.execute("SELECT value FROM fixture").fetchone()[0] == "snapshot data"


def test_backup_in_memory_requires_explicit_path(tmp_path, monkeypatch):
    monkeypatch.setenv("PAYCYCLE_DB", str(tmp_path / "unrelated.db"))
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("ATTACH DATABASE ? AS attached", (str(tmp_path / "attached.db"),))
        with pytest.raises(ValueError, match="explicit.*path"):
            db.backup(conn)
    assert not (tmp_path / "backups").exists()


def test_goals_table_and_rollover_column_added_to_old_db(tmp_path):
    p = tmp_path / "old.db"
    old = sqlite3.connect(p)
    old.executescript(db.SCHEMA.split("CREATE TABLE IF NOT EXISTS goals")[0])   # first-version schema, no goals
    old.execute("INSERT INTO categories(name) VALUES ('Groceries')")
    old.commit(); old.close()
    assert "rollover" not in {r[1] for r in sqlite3.connect(p).execute("PRAGMA table_info(categories)")}
    c = db.connect(p)
    assert "rollover" in {r["name"] for r in c.execute("PRAGMA table_info(categories)")}
    assert c.execute("SELECT rollover FROM categories").fetchone()[0] == 0
    assert c.execute("SELECT count(*) FROM sqlite_master WHERE name='goals'").fetchone()[0] == 1
    c.close()
    db.connect(p).close()                                                        # idempotent
