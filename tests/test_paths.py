"""Where the database lives, and the CLI entry points that pick it."""
import os
import subprocess
import sys
from pathlib import Path

from paycycle import cli, db


def _clear(monkeypatch):
    for v in ("PAYCYCLE_DB", "XDG_DATA_HOME"):
        monkeypatch.delenv(v, raising=False)


def test_default_is_xdg_data_home(monkeypatch, tmp_path):
    _clear(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert db.default_path() == tmp_path / ".local/share/paycycle/paycycle.db"
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert db.default_path() == tmp_path / "data/paycycle/paycycle.db"
    monkeypatch.setenv("XDG_DATA_HOME", "relative/ignored")          # the XDG spec says relative paths are invalid
    assert db.default_path() == tmp_path / ".local/share/paycycle/paycycle.db"


def test_env_override_wins(monkeypatch, tmp_path):
    _clear(monkeypatch)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("PAYCYCLE_DB", str(tmp_path / "new.db"))
    assert db.default_path() == tmp_path / "new.db"


def test_connect_creates_a_private_folder_but_leaves_existing_ones_alone(tmp_path):
    p = tmp_path / "fresh" / "nested" / "paycycle.db"
    db.connect(p).close()
    assert (p.parent.stat().st_mode & 0o777) == 0o700 and (p.stat().st_mode & 0o777) == 0o600
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    db.connect(shared / "b.db").close()
    assert (shared.stat().st_mode & 0o777) == 0o755


def test_cli_db_flag(monkeypatch, tmp_path, capsys):
    _clear(monkeypatch)
    monkeypatch.setenv("PAYCYCLE_DB", str(tmp_path / "unused.db"))     # restored after the test
    target = tmp_path / "flag.db"
    assert cli.main(["--db", str(target), "goals"]) == 0
    assert target.exists() and not (tmp_path / "unused.db").exists()
    assert capsys.readouterr().out.strip() == "No goals yet."


def test_serve_passes_host_and_port_to_uvicorn(monkeypatch, tmp_path, capsys):
    import uvicorn
    monkeypatch.setenv("PAYCYCLE_DB", str(tmp_path / "s.db"))
    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw, app=app))
    assert cli.main(["serve", "--port", "8799"]) == 0
    assert seen["host"] == "127.0.0.1" and seen["port"] == 8799
    assert "warning" not in capsys.readouterr().err
    assert cli.main(["serve", "--host", "0.0.0.0"]) == 0
    assert seen["port"] == 8780 and "no login" in capsys.readouterr().err


def test_python_dash_m_runs(tmp_path):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    env["PAYCYCLE_DB"] = str(tmp_path / "m.db")
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-m", "paycycle", "--help"], cwd=root, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "paycycle" in r.stdout and "serve" in r.stdout and "demo" in r.stdout
