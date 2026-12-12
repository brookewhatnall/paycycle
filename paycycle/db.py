import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS groups(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  colour TEXT NOT NULL DEFAULT '#8b93a7', icon TEXT NOT NULL DEFAULT '',
  sort INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS categories(
  id INTEGER PRIMARY KEY, group_id INTEGER REFERENCES groups(id),
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  kind TEXT NOT NULL DEFAULT 'expense' CHECK(kind IN ('expense','income','transfer','savings')),
  colour TEXT NOT NULL DEFAULT '#8b93a7', icon TEXT NOT NULL DEFAULT '',
  logo BLOB, logo_mime TEXT, sort INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS imports(
  id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, filename TEXT NOT NULL DEFAULT '',
  via TEXT NOT NULL CHECK(via IN ('tab','chat','legacy')),
  rows_total INTEGER NOT NULL, rows_new INTEGER NOT NULL, rows_updated INTEGER NOT NULL, rows_skipped INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS rules(
  id INTEGER PRIMARY KEY,
  match_type TEXT NOT NULL CHECK(match_type IN ('merchant','starts_with','contains')),
  pattern TEXT NOT NULL, category_id INTEGER NOT NULL REFERENCES categories(id),
  origin TEXT NOT NULL CHECK(origin IN ('learned','user','legacy')), created_at TEXT NOT NULL,
  UNIQUE(match_type, pattern));
CREATE TABLE IF NOT EXISTS transactions(
  id TEXT PRIMARY KEY, product TEXT NOT NULL, type TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL, completed_at TEXT, date TEXT NOT NULL,
  description TEXT NOT NULL, merchant_key TEXT NOT NULL,
  amount_cents INTEGER NOT NULL, fee_cents INTEGER NOT NULL DEFAULT 0,
  currency TEXT NOT NULL, state TEXT NOT NULL, balance_cents INTEGER,
  category_id INTEGER REFERENCES categories(id),
  category_source TEXT NOT NULL DEFAULT 'none' CHECK(category_source IN ('none','rule','user','legacy')),
  rule_id INTEGER REFERENCES rules(id) ON DELETE SET NULL,
  note TEXT NOT NULL DEFAULT '', import_id INTEGER REFERENCES imports(id), created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS tx_date ON transactions(date);
CREATE INDEX IF NOT EXISTS tx_key ON transactions(merchant_key);
CREATE INDEX IF NOT EXISTS tx_cat ON transactions(category_id);
CREATE TABLE IF NOT EXISTS plan(
  cycle_start TEXT NOT NULL, category_id INTEGER NOT NULL REFERENCES categories(id),
  amount_cents INTEGER NOT NULL CHECK(amount_cents >= 0), PRIMARY KEY(cycle_start, category_id));
CREATE TABLE IF NOT EXISTS plan_income(cycle_start TEXT PRIMARY KEY, amount_cents INTEGER NOT NULL CHECK(amount_cents >= 0));
CREATE TABLE IF NOT EXISTS recurring(
  merchant_key TEXT PRIMARY KEY, label TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('bill','subscription','other')),
  status TEXT NOT NULL CHECK(status IN ('detected','confirmed','dismissed')),
  cadence_days INTEGER NOT NULL, typical_cents INTEGER NOT NULL, varies INTEGER NOT NULL DEFAULT 0,
  last_date TEXT NOT NULL, next_due TEXT NOT NULL, category_id INTEGER REFERENCES categories(id), updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS goals(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  target_cents INTEGER NOT NULL CHECK(target_cents > 0), target_date TEXT,
  category_id INTEGER REFERENCES categories(id),
  start_cents INTEGER NOT NULL DEFAULT 0,
  colour TEXT NOT NULL DEFAULT '#5fc6e8', icon TEXT NOT NULL DEFAULT '🎯',
  sort INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS splits(
  txn_id TEXT NOT NULL REFERENCES transactions(id) ON DELETE CASCADE, line INTEGER NOT NULL,
  category_id INTEGER NOT NULL REFERENCES categories(id), amount_cents INTEGER NOT NULL,
  note TEXT NOT NULL DEFAULT '', PRIMARY KEY(txn_id, line));
CREATE TABLE IF NOT EXISTS split_templates(merchant_key TEXT PRIMARY KEY, lines_json TEXT NOT NULL);
"""

# The one place every report reads money from: one row per unsplit transaction, or one row per split line.
# net_cents = amount - fee (unsplit) or the line amount (split). Rows with amount 0 and fee 0 are ignored.
LEDGER_VERSION = "1"
LEDGER_VIEW = """
CREATE VIEW ledger AS
  SELECT t.id txn_id, 0 line, t.date, t.started_at, t.product, t.currency, t.merchant_key, t.description,
         t.category_id, t.amount_cents - t.fee_cents net_cents, 0 is_split
    FROM transactions t
   WHERE NOT EXISTS (SELECT 1 FROM splits s WHERE s.txn_id = t.id)
     AND NOT (t.amount_cents = 0 AND t.fee_cents = 0)
  UNION ALL
  SELECT t.id, s.line, t.date, t.started_at, t.product, t.currency, t.merchant_key, t.description,
         s.category_id, s.amount_cents, 1
    FROM splits s JOIN transactions t ON t.id = s.txn_id
"""

# Columns added after the first schema; connect() adds them to older DBs.
MIGRATIONS = [("categories", "rollover", "ALTER TABLE categories ADD COLUMN rollover INTEGER NOT NULL DEFAULT 0"),
              ("goals", "product", "ALTER TABLE goals ADD COLUMN product TEXT")]

DEFAULT_META = {"cycle_start_day": "10", "counted_products": "Current", "default_income_cents": "0", "schema": "1"}


def default_path() -> Path:
    """$PAYCYCLE_DB, else $XDG_DATA_HOME/paycycle/paycycle.db."""
    if os.environ.get("PAYCYCLE_DB"):
        return Path(os.environ["PAYCYCLE_DB"]).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or ""
    data = Path(base).expanduser() if base and Path(base).is_absolute() else Path.home() / ".local/share"
    return data / "paycycle" / "paycycle.db"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    p = Path(path) if path else default_path()
    if not p.parent.exists():
        p.parent.mkdir(parents=True)
        os.chmod(p.parent, 0o700)                            # only a folder we created; never chmod e.g. /tmp
    c = sqlite3.connect(p, timeout=5, isolation_level=None)   # autocommit; use `with tx(c):` for multi-statement writes
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=5000")
    c.executescript(SCHEMA)
    for table, col, ddl in MIGRATIONS:
        if col not in {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}:
            c.execute(ddl)
    for k, v in DEFAULT_META.items():
        c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES (?, ?)", (k, v))
    has_view = c.execute("SELECT 1 FROM sqlite_master WHERE type='view' AND name='ledger'").fetchone()
    if not has_view or get_meta(c, "ledger_version") != LEDGER_VERSION:
        c.execute("DROP VIEW IF EXISTS ledger")
        c.execute(LEDGER_VIEW)
        set_meta(c, "ledger_version", LEDGER_VERSION)
    os.chmod(p, 0o600)
    return c


class tx:
    """`with tx(conn):` = BEGIN IMMEDIATE ... COMMIT, ROLLBACK on error."""
    def __init__(self, conn): self.c = conn
    def __enter__(self): self.c.execute("BEGIN IMMEDIATE"); return self.c
    def __exit__(self, et, *_):
        self.c.execute("ROLLBACK" if et else "COMMIT")
        return False


def get_meta(c, key: str) -> str | None:
    r = c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return r[0] if r else None


def set_meta(c, key: str, value: str) -> None:
    c.execute("INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def counted_products(c) -> list[str]:
    return [p.strip() for p in (get_meta(c, "counted_products") or "Current").split(",") if p.strip()]


def backup(c, path: Path | str | None = None, keep: int = 20) -> Path:
    """Snapshot the connection's main database into a sibling backups directory.

    An explicit path chooses the base directory, not the database to copy.
    """
    if path is None:
        path = next((filename for _, name, filename in c.execute("PRAGMA database_list") if name == "main"), "")
        if not path:
            raise ValueError("An explicit backup path is required for a database without a file")
    p = Path(path)
    d = p.parent / "backups"
    d.mkdir(exist_ok=True)
    out = d / f"budget-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
    dst = sqlite3.connect(out)
    c.backup(dst)
    dst.close()
    for old in sorted(d.glob("budget-*.db"))[:-keep]:
        old.unlink()
    return out
