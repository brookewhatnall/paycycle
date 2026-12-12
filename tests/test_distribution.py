"""Distribution checks using only generated budgets and isolated destinations."""
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tomllib

import pytest
from fastapi.testclient import TestClient

from paycycle import __version__, demo
from paycycle.web import create_app

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "skills" / "paycycle" / "read.py"


def test_release_version_matches_metadata_and_changelog():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["version"] == __version__ == "0.2.0"
    assert "## [0.2.0] - 2026-12-12" in (ROOT / "CHANGELOG.md").read_text()


def test_skill_description_fits_hermes_index():
    metadata = HELPER.with_name("SKILL.md").read_text().split("---", 2)[1]
    description = next(line.removeprefix("description: ") for line in metadata.splitlines()
                       if line.startswith("description: "))
    assert 0 < len(description) <= 60


def test_demo_mode_labels_fiction_and_refuses_csv_import(conn):
    with TestClient(create_app(extra_hosts="", demo_mode=True), base_url="http://127.0.0.1") as client:
        page = client.get("/")
        assert "Demo · fictional data" in page.text
        assert 'data-demo="true"' in page.text
        assert client.get("/api/budget/summary").status_code == 200
        response = client.post("/api/budget/import", json={"text": "not a statement", "filename": "example.csv"})
        assert response.status_code == 403
        assert "disabled in the demo" in response.json()["error"]
        assert conn.execute("SELECT count(*) FROM imports").fetchone()[0] == 0


def test_demo_cli_refuses_explicit_database(tmp_path):
    chosen = tmp_path / "not-for-the-demo.db"
    result = subprocess.run([sys.executable, "-m", "paycycle", "--db", str(chosen), "serve-demo"],
                            capture_output=True, timeout=10, text=True)
    assert result.returncode == 2
    assert "serve-demo does not take --db" in result.stderr
    assert not chosen.exists()


def test_demo_generator_needs_no_database_copies(tmp_path):
    path = tmp_path / "demo.db"
    assert demo.create(path)["transactions"] > 0
    assert not (tmp_path / "backups").exists()


@pytest.mark.parametrize("view", ["summary", "categories", "goals"])
def test_skill_matches_cli_without_copying_budget(tmp_path, view):
    database = tmp_path / "budget with space & ?.db"
    demo.create(database)
    env = dict(os.environ, PAYCYCLE_DB=str(database), TMPDIR=str(tmp_path),
               PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(ROOT))
    expected = subprocess.check_output([sys.executable, "-m", "paycycle", view], env=env, text=True)
    before = database.read_bytes()
    actual = subprocess.check_output([sys.executable, str(HELPER), view], env=env, text=True, cwd=tmp_path)
    assert actual == expected
    assert database.read_bytes() == before
    assert {p.name for p in tmp_path.iterdir()} <= {database.name, f"{database.name}-wal", f"{database.name}-shm"}
    wal = database.with_name(f"{database.name}-wal")
    assert not wal.exists() or wal.stat().st_size == 0
    assert "Example Employer" not in actual


def test_skill_sees_committed_changes_in_active_wal(conn):
    database = Path(os.environ["PAYCYCLE_DB"])
    conn.execute("PRAGMA wal_autocheckpoint = 0")
    conn.execute("INSERT INTO goals(name, target_cents, created_at) VALUES (?, ?, ?)",
                 ("Fictional WAL goal", 10000, "2026-01-01T00:00:00Z"))
    wal = database.with_name(f"{database.name}-wal")
    before = wal.read_bytes()
    assert before
    result = subprocess.check_output([sys.executable, str(HELPER), "goals"],
                                     env=dict(os.environ, PYTHONPATH=str(ROOT)), text=True, timeout=10)
    assert "Fictional WAL goal" in result
    assert wal.read_bytes() == before


@pytest.mark.parametrize("view,db_kind,error", [
    ("summary", "unset", "Set PAYCYCLE_DB"),
    ("summary", "missing", "Set PAYCYCLE_DB"),
    ("summary", "old", "Check the database version"),
    ("import", "unset", "invalid choice"),
])
def test_skill_fails_closed(tmp_path, view, db_kind, error):
    target = tmp_path / "unusable.db"
    env = dict(os.environ, PYTHONPATH=str(ROOT), XDG_DATA_HOME=str(tmp_path / "xdg"))
    env.pop("PAYCYCLE_DB", None)
    if db_kind != "unset":
        env["PAYCYCLE_DB"] = str(target)
    if db_kind == "old":
        with sqlite3.connect(target) as connection:
            connection.execute("CREATE TABLE old_schema (id INTEGER)")
    result = subprocess.run([sys.executable, str(HELPER), view], env=env, capture_output=True, timeout=10, text=True)
    assert result.returncode == 2
    assert error in result.stderr
    assert not result.stdout
    assert not (tmp_path / "xdg").exists()
    assert target.exists() == (db_kind == "old")


def test_installer_refuses_existing_target(tmp_path):
    existing = tmp_path / "existing install"
    existing.mkdir()
    marker = existing / "keep-me"
    marker.write_text("unchanged", encoding="utf-8")
    result = subprocess.run(["sh", str(ROOT / "scripts" / "install.sh"), str(existing)],
                            capture_output=True, timeout=10, text=True)
    assert result.returncode != 0
    assert "already exists" in result.stderr
    assert sorted(p.name for p in existing.iterdir()) == ["keep-me"]
    assert marker.read_text(encoding="utf-8") == "unchanged"
