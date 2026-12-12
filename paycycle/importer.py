"""Import orchestration: parse, back up, insert/update, auto-file, detect recurring."""
from datetime import date

from . import db, recurring, rules
from .revolut import parse

MAX_BYTES = 5_000_000
VIAS = ("tab", "chat", "legacy")


def import_csv(conn, text: str, filename: str, via: str, today: date | None = None, *, backup: bool = True) -> dict:
    if via not in VIAS:
        raise ValueError("via must be tab, chat or legacy")
    if not isinstance(text, str):
        raise ValueError("the file must be text")
    if len(text.encode()) > MAX_BYTES:
        raise ValueError("File is larger than 5 MB.")
    res = parse(text)                       # raises RevolutFormatError with a readable message
    if backup:
        db.backup(conn)
    new_ids, updated = [], 0
    with db.tx(conn):
        imp = conn.execute("INSERT INTO imports(created_at, filename, via, rows_total, rows_new, rows_updated, rows_skipped) "
                           "VALUES (?,?,?,?,0,0,?)", (db.now_iso(), str(filename)[:200], via, res.total, res.skipped)).lastrowid
        for r in res.rows:
            old = conn.execute("SELECT state, completed_at, balance_cents FROM transactions WHERE id = ?", (r.id,)).fetchone()
            if old is None:
                conn.execute("INSERT INTO transactions(id, product, type, started_at, completed_at, date, description, merchant_key, "
                             "amount_cents, fee_cents, currency, state, balance_cents, import_id, created_at) "
                             "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (r.id, r.product, r.type, r.started_at, r.completed_at, r.date, r.description, r.merchant_key,
                              r.amount_cents, r.fee_cents, r.currency, r.state, r.balance_cents, imp, db.now_iso()))
                new_ids.append(r.id)
            elif (old["state"], old["completed_at"], old["balance_cents"]) != (r.state, r.completed_at, r.balance_cents):
                conn.execute("UPDATE transactions SET state=?, completed_at=?, balance_cents=? WHERE id=?",
                             (r.state, r.completed_at, r.balance_cents, r.id))
                updated += 1
        auto = rules.apply_templates(conn, new_ids)          # same merchant + same amount -> remembered split
        auto += rules.apply(conn, ids=new_ids)
        conn.execute("UPDATE imports SET rows_new=?, rows_updated=? WHERE id=?", (len(new_ids), updated, imp))
        recurring.detect(conn, today or date.today())
    return {"import_id": imp, "new": len(new_ids), "updated": updated, "skipped": res.skipped,
            "auto_filed": auto, "uncategorized": uncategorized_count(conn)}


def uncategorized_count(conn) -> int:
    """Rows that count toward totals (EUR, counted product) and have no category."""
    products = db.counted_products(conn)
    return conn.execute(f"SELECT count(*) FROM ledger WHERE category_id IS NULL AND currency = 'EUR' "
                        f"AND product IN ({','.join('?' * len(products))})", products).fetchone()[0]


def list_imports(conn, limit: int = 20) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM imports ORDER BY id DESC LIMIT ?", (limit,))]


def summary_line(out: dict) -> str:
    return (f"{out['new']} new · {out['updated']} updated · {out['skipped']} skipped (reverted/declined) · "
            f"{out['auto_filed']} filed automatically · {out['uncategorized']} need a category")
