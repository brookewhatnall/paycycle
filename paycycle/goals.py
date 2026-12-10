"""Savings goals.

A goal tracks progress one of three ways:
- category_id: a savings-kind category; contributions = -SUM(net) of its ledger rows (counted products, EUR),
  so money moved out of the account into savings is positive and a withdrawal back reduces it.
- product: an account product from the statement (e.g. a savings vault); saved = that product's newest balance (exact, incl. interest).
- neither: start_cents only, edited by hand.
saved = start_cents + (contributions | product balance).
"""
import math
from datetime import date

from . import catalog, db
from .cycles import cycle_end, cycle_start, next_cycle_start

FIELDS = ("name", "target_cents", "target_date", "category_id", "product", "start_cents", "colour", "icon")


def _target_date(v) -> str | None:
    if v in (None, ""):
        return None
    try:
        return date.fromisoformat(str(v)).isoformat()
    except ValueError:
        raise ValueError("target_date must be a date like 2027-06-01") from None


def _category(conn, v) -> int | None:
    if v is None:
        return None
    cid = catalog.require_category(conn, v)
    if catalog.get_category(conn, cid)["kind"] != "savings":
        raise ValueError("a goal's category must be a savings category")
    return cid


def _product(v) -> str | None:
    if v in (None, ""):
        return None
    if not isinstance(v, str) or not 1 <= len(v.strip()) <= 40:
        raise ValueError("product must be 1-40 characters")
    return v.strip()


def _target(v) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= catalog.MAX_CENTS:
        raise ValueError("target_cents must be between 1 and 100,000,000")
    return v


def _validate(conn, b: dict, partial: bool, current: dict | None = None) -> dict:
    if not isinstance(b, dict):
        raise ValueError("expected a JSON object")
    out: dict = {}
    if "name" in b or not partial:
        out["name"] = catalog._name(b.get("name"))
    if "target_cents" in b or not partial:
        out["target_cents"] = _target(b.get("target_cents"))
    if "target_date" in b:
        out["target_date"] = _target_date(b["target_date"])
    if "category_id" in b:
        out["category_id"] = _category(conn, b["category_id"])
    if "product" in b:
        out["product"] = _product(b["product"])
    if "start_cents" in b:
        out["start_cents"] = catalog.cents(b["start_cents"], "start_cents")
    if "colour" in b:
        out["colour"] = catalog._colour(b["colour"])
    if "icon" in b:
        out["icon"] = catalog._icon(b["icon"])
    if "archived" in b and partial:
        out["archived"] = catalog._bool(b["archived"], "archived")
    merged = {**(current or {}), **out}
    if merged.get("category_id") is not None and merged.get("product") is not None:
        raise ValueError("a goal tracks either a savings category or a product balance, not both")
    return out


def _unique(conn, name: str, exclude: int | None = None) -> None:
    if conn.execute("SELECT 1 FROM goals WHERE name = ? COLLATE NOCASE AND id IS NOT ?", (name, exclude)).fetchone():
        raise ValueError(f"a goal named {name!r} already exists")


def _raw(conn, gid: int) -> dict:
    r = conn.execute("SELECT * FROM goals WHERE id = ?", (gid,)).fetchone()
    if not r:
        raise LookupError("no such goal")
    return dict(r)


def create_goal(conn, body: dict, today: date | None = None) -> dict:
    v = _validate(conn, body, partial=False)
    _unique(conn, v["name"])
    v.setdefault("colour", "#5fc6e8")
    v.setdefault("icon", "🎯")
    sort = conn.execute("SELECT coalesce(max(sort), -1) + 1 FROM goals").fetchone()[0]
    cols = list(v) + ["sort", "created_at"]
    gid = conn.execute(f"INSERT INTO goals({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                       (*v.values(), sort, db.now_iso())).lastrowid
    return get_goal(conn, gid, today or date.today())


def update_goal(conn, gid: int, body: dict, today: date | None = None) -> dict:
    cur = _raw(conn, gid)
    v = _validate(conn, body, partial=True, current=cur)
    if not v:
        raise ValueError("nothing to change")
    if "name" in v:
        _unique(conn, v["name"], gid)
    conn.execute(f"UPDATE goals SET {', '.join(k + '=?' for k in v)} WHERE id = ?", (*v.values(), gid))
    return get_goal(conn, gid, today or date.today())


def archive_goal(conn, gid: int, today: date | None = None) -> dict:
    _raw(conn, gid)
    conn.execute("UPDATE goals SET archived = 1 WHERE id = ?", (gid,))
    return get_goal(conn, gid, today or date.today())


# ---------------------------------------------------------------- progress

def _contrib(conn, cid: int, start: date | None = None, end: date | None = None) -> int:
    p = db.counted_products(conn)
    q = f"SELECT -coalesce(SUM(net_cents), 0) FROM ledger WHERE category_id = ? AND currency = 'EUR' AND product IN ({','.join('?' * len(p))})"
    args: list = [cid, *p]
    if start:
        q += " AND date BETWEEN ? AND ?"
        args += [start.isoformat(), end.isoformat()]
    return conn.execute(q, args).fetchone()[0]


def _balance(conn, product: str, before: str | None = None, upto: str | None = None) -> int:
    q = "SELECT balance_cents FROM transactions WHERE product = ? AND currency = 'EUR' AND balance_cents IS NOT NULL"
    args: list = [product]
    if before:
        q += " AND date < ?"; args.append(before)
    if upto:
        q += " AND date <= ?"; args.append(upto)
    r = conn.execute(q + " ORDER BY started_at DESC, rowid DESC LIMIT 1", args).fetchone()
    return r[0] if r else 0


def cycles_left(current: date, target: date, start_day: int) -> int:
    """Cycle starts from the current cycle up to and including the cycle containing target (min 1)."""
    last = cycle_start(target, start_day)
    n, c = 0, current
    while c <= last and n < 1200:
        n += 1
        c = next_cycle_start(c)
    return max(n, 1)


def _progress(conn, g: dict, today: date) -> dict:
    sd = catalog.cycle_start_day(conn)
    cs = cycle_start(today, sd)
    ce = cycle_end(cs)
    if g["product"]:
        saved = g["start_cents"] + _balance(conn, g["product"])
        this = _balance(conn, g["product"], upto=min(ce, today).isoformat()) - _balance(conn, g["product"], before=cs.isoformat())
    elif g["category_id"] is not None:
        saved = g["start_cents"] + _contrib(conn, g["category_id"])
        this = _contrib(conn, g["category_id"], cs, ce)
    else:
        saved, this = g["start_cents"], 0
    remaining = max(g["target_cents"] - saved, 0)
    per_cycle, on_track, left = None, None, None
    if g["target_date"]:
        left = cycles_left(cs, date.fromisoformat(g["target_date"]), sd)
        per_cycle = math.ceil(remaining / left)
        on_track = this >= per_cycle
    return {"id": g["id"], "name": g["name"], "colour": g["colour"], "icon": g["icon"],
            "target_cents": g["target_cents"], "saved_cents": saved, "remaining_cents": remaining,
            "this_cycle_cents": this, "per_cycle_needed": per_cycle, "cycles_left": left,
            "target_date": g["target_date"], "on_track": on_track, "done": saved >= g["target_cents"],
            "category_id": g["category_id"], "product": g["product"], "start_cents": g["start_cents"],
            "archived": bool(g["archived"])}


def get_goal(conn, gid: int, today: date) -> dict:
    return _progress(conn, _raw(conn, gid), today)


def list_goals(conn, today: date, include_archived: bool = False) -> list[dict]:
    where = "" if include_archived else " WHERE archived = 0"
    return [_progress(conn, dict(r), today) for r in conn.execute(f"SELECT * FROM goals{where} ORDER BY sort, id")]


def summary_goals(conn, today: date) -> list[dict]:
    return list_goals(conn, today)


def products(conn) -> list[dict]:
    """Every product seen, with its newest EUR balance, for the goal editor's select."""
    counted = set(db.counted_products(conn))
    out = []
    for (prod,) in conn.execute("SELECT DISTINCT product FROM transactions ORDER BY product").fetchall():
        r = conn.execute("SELECT balance_cents, date FROM transactions WHERE product = ? AND currency = 'EUR' "
                         "AND balance_cents IS NOT NULL ORDER BY started_at DESC, rowid DESC LIMIT 1", (prod,)).fetchone()
        last = conn.execute("SELECT max(date) FROM transactions WHERE product = ?", (prod,)).fetchone()[0]
        out.append({"product": prod, "last_balance_cents": r["balance_cents"] if r else None,
                    "last_date": last, "counted": prod in counted})
    return out
