"""Find repeating outgoing payments (same merchant, regular gap, similar amount)."""
from datetime import date, timedelta
from itertools import groupby
from statistics import median

from . import db

CADENCES = [(7, 2), (14, 3), (30, 4), (91, 10), (365, 20)]       # (days, tolerance)
BILL_FROM_CENTS = 4000                                            # first guess only; the user can change kind
KINDS = {"bill", "subscription", "other"}
STATUSES = {"detected", "confirmed", "dismissed"}


def _candidates(conn):
    products = db.counted_products(conn)
    q = f"""SELECT t.merchant_key k, t.date d, t.description desc_, t.category_id cid, -t.net_cents out
            FROM ledger t LEFT JOIN categories c ON c.id = t.category_id
            WHERE t.currency = 'EUR' AND t.net_cents < 0 AND t.product IN ({','.join('?'*len(products))})
              AND (c.kind IS NULL OR c.kind = 'expense')
            ORDER BY t.merchant_key, t.date, t.started_at"""
    return conn.execute(q, products).fetchall()


def detect(conn, today: date) -> int:
    found = 0
    for key, grp in groupby(_candidates(conn), key=lambda r: r["k"]):
        rows = list(grp)
        by_day: dict[str, int] = {}
        for r in rows:
            by_day[r["d"]] = by_day.get(r["d"], 0) + r["out"]
        days = sorted(date.fromisoformat(d) for d in by_day)
        if len(days) < 3:
            continue
        gaps = [(b - a).days for a, b in zip(days, days[1:])]
        med = median(gaps)
        cad = next(((c, tol) for c, tol in CADENCES if abs(med - c) <= tol), None)
        if not cad:
            continue
        c, tol = cad
        if sum(abs(g - c) <= tol for g in gaps) < max(2, round(len(gaps) * 0.66)):
            continue
        amounts = [by_day[d.isoformat()] for d in days]
        typical = int(median(amounts))
        spread = (max(amounts) - min(amounts)) / typical if typical else 1.0
        if spread > 0.5:
            continue
        last = days[-1]
        if (today - last).days > 2 * c + tol:                    # stopped paying it
            continue
        found += 1
        _upsert(conn, key, rows[-1]["desc_"], c, typical, spread > 0.05, last, last + timedelta(days=c), rows[-1]["cid"])
    return found


def _upsert(conn, key, label, cadence, typical, varies, last, next_due, cid):
    kind = "bill" if typical >= BILL_FROM_CENTS else "subscription"
    conn.execute(
        "INSERT INTO recurring(merchant_key, label, kind, status, cadence_days, typical_cents, varies, last_date, next_due, category_id, updated_at) "
        "VALUES (?,?,?,'detected',?,?,?,?,?,?,?) ON CONFLICT(merchant_key) DO UPDATE SET "
        "cadence_days=excluded.cadence_days, typical_cents=excluded.typical_cents, varies=excluded.varies, "
        "last_date=excluded.last_date, next_due=excluded.next_due, category_id=excluded.category_id, updated_at=excluded.updated_at",
        (key, label, kind, cadence, typical, int(varies), last.isoformat(), next_due.isoformat(), cid, db.now_iso()))


def _row(r) -> dict:
    d = dict(r)
    d["varies"] = bool(d["varies"])
    return d


def update(conn, key: str, body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValueError("expected a JSON object")
    allowed = {"status": STATUSES, "kind": KINDS}
    sets, args = [], []
    for f, ok in allowed.items():
        if f in body:
            if body[f] not in ok:
                raise ValueError(f"{f} must be one of {sorted(ok)}")
            sets.append(f"{f}=?"); args.append(body[f])
    if "label" in body:
        label = str(body["label"]).strip()
        if not 1 <= len(label) <= 60:
            raise ValueError("label must be 1-60 characters")
        sets.append("label=?"); args.append(label)
    if not sets:
        raise ValueError("nothing to change")
    sets.append("updated_at=?"); args.append(db.now_iso())
    n = conn.execute(f"UPDATE recurring SET {', '.join(sets)} WHERE merchant_key=?", (*args, key)).rowcount
    if not n:
        raise LookupError("no such recurring payment")
    return _row(conn.execute("SELECT * FROM recurring WHERE merchant_key=?", (key,)).fetchone())


def track(conn, txn_id: str, cadence_days: int, kind: str) -> dict:
    """Mark a payment as recurring by hand (from a transaction's menu)."""
    t = conn.execute("SELECT merchant_key, description, date, amount_cents, fee_cents, category_id FROM transactions WHERE id=?", (txn_id,)).fetchone()
    if not t:
        raise LookupError("no such transaction")
    if isinstance(cadence_days, bool) or cadence_days not in {c for c, _ in CADENCES}:
        raise ValueError("cadence_days must be 7, 14, 30, 91 or 365")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {sorted(KINDS)}")
    last = date.fromisoformat(t["date"])
    with db.tx(conn):
        _upsert(conn, t["merchant_key"], t["description"], cadence_days, -(t["amount_cents"] - t["fee_cents"]), False,
                last, last + timedelta(days=cadence_days), t["category_id"])
        return update(conn, t["merchant_key"], {"status": "confirmed", "kind": kind})


def list_all(conn) -> dict:
    """Non-dismissed (confirmed first, then by next due) plus the dismissed ones separately."""
    rows = [_row(r) for r in conn.execute(
        "SELECT * FROM recurring ORDER BY CASE status WHEN 'confirmed' THEN 0 WHEN 'detected' THEN 1 ELSE 2 END, next_due, label")]
    return {"rows": [r for r in rows if r["status"] != "dismissed"], "dismissed": [r for r in rows if r["status"] == "dismissed"]}
