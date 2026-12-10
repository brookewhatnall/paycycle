"""Groups, categories, logos and the per-cycle plan. All validation lives here (never trust the browser).

Archive, never delete: history keeps its category. Errors raise ValueError (bad input) or LookupError (unknown id).
"""
import json
import re
from datetime import date

from . import db

KINDS = ("expense", "income", "transfer", "savings")
COLOUR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_LOGO = 256 * 1024
MAX_CENTS = 100_000_000
_TABLES = {"groups", "categories"}


# ---------------------------------------------------------------- validation helpers

def _name(v) -> str:
    if not isinstance(v, str):
        raise ValueError("name must be text")
    s = v.strip()
    if not 1 <= len(s) <= 40:
        raise ValueError("name must be 1-40 characters")
    return s


def _colour(v) -> str:
    if not isinstance(v, str) or not COLOUR_RE.match(v):
        raise ValueError("colour must look like #22aa66")
    return v.lower()


def _icon(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ValueError("icon must be text")
    s = v.strip()
    if len(s) > 8:
        raise ValueError("icon must be at most 8 characters")
    return s


def _kind(v) -> str:
    if v not in KINDS:
        raise ValueError("kind must be expense, income, transfer or savings")
    return v


def _bool(v, field: str) -> int:
    if not isinstance(v, bool) and v not in (0, 1):
        raise ValueError(f"{field} must be true or false")
    return int(bool(v))


def cents(v, field: str = "amount_cents") -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"{field} must be a whole number of cents")
    if not 0 <= v <= MAX_CENTS:
        raise ValueError(f"{field} must be between 0 and 100,000,000")
    return v


def _int_id(v, field: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"{field} must be an integer id")
    return v


def _group_id(conn, v) -> int | None:
    if v is None:
        return None
    gid = _int_id(v, "group_id")
    r = conn.execute("SELECT archived FROM groups WHERE id = ?", (gid,)).fetchone()
    if not r:
        raise ValueError("no such group")
    if r[0]:
        raise ValueError("that group is archived")
    return gid


def _unique(conn, table: str, name: str, exclude_id: int | None = None) -> None:
    r = conn.execute(f"SELECT id, archived FROM {table} WHERE name = ? COLLATE NOCASE AND id IS NOT ?",
                     (name, exclude_id)).fetchone()
    if r:
        what = "group" if table == "groups" else "category"
        raise ValueError(f"a {what} named {name!r} already exists" + (" (archived)" if r["archived"] else ""))


def _check_body(body) -> dict:
    if not isinstance(body, dict):
        raise ValueError("expected a JSON object")
    return body


def cycle_start_day(conn) -> int:
    return int(db.get_meta(conn, "cycle_start_day") or 10)


def parse_cycle(conn, v) -> date:
    """A cycle start as date; must fall on the configured start day."""
    if isinstance(v, date):
        d = v
    else:
        try:
            d = date.fromisoformat(str(v))
        except ValueError:
            raise ValueError("cycle must be a date like 2026-12-10") from None
    if d.day != cycle_start_day(conn):
        raise ValueError(f"cycle must start on day {cycle_start_day(conn)} of a month")
    return d


def _iso(v) -> str:
    return v.isoformat() if isinstance(v, date) else str(v)


# ---------------------------------------------------------------- row shapes

_CAT_COLS = "id, group_id, name, kind, colour, icon, logo IS NOT NULL AS has_logo, sort, archived, rollover"


def _group_row(r) -> dict:
    return {"id": r["id"], "name": r["name"], "colour": r["colour"], "icon": r["icon"],
            "sort": r["sort"], "archived": bool(r["archived"])}


def _cat_row(r) -> dict:
    return {"id": r["id"], "group_id": r["group_id"], "name": r["name"], "kind": r["kind"], "colour": r["colour"],
            "icon": r["icon"], "has_logo": bool(r["has_logo"]), "sort": r["sort"], "archived": bool(r["archived"]),
            "rollover": bool(r["rollover"])}


def get_group(conn, gid: int) -> dict:
    r = conn.execute("SELECT * FROM groups WHERE id = ?", (gid,)).fetchone()
    if not r:
        raise LookupError("no such group")
    return _group_row(r)


def get_category(conn, cid: int) -> dict:
    r = conn.execute(f"SELECT {_CAT_COLS} FROM categories WHERE id = ?", (cid,)).fetchone()
    if not r:
        raise LookupError("no such category")
    return _cat_row(r)


def list_tree(conn, include_archived: bool = False) -> dict:
    arch = "" if include_archived else " WHERE archived = 0"
    groups = [_group_row(r) for r in conn.execute(f"SELECT * FROM groups{arch} ORDER BY sort, id")]
    cats = [_cat_row(r) for r in conn.execute(f"SELECT {_CAT_COLS} FROM categories{arch} ORDER BY sort, id")]
    by_group: dict[int | None, list] = {}
    for c in cats:
        by_group.setdefault(c["group_id"], []).append(c)
    known = {g["id"] for g in groups}
    for g in groups:
        g["categories"] = by_group.get(g["id"], [])
    ungrouped = [c for c in cats if c["group_id"] is None or c["group_id"] not in known]
    return {"groups": groups, "ungrouped": ungrouped}


# ---------------------------------------------------------------- groups

def create_group(conn, body: dict) -> dict:
    b = _check_body(body)
    name = _name(b.get("name"))
    colour = _colour(b["colour"]) if "colour" in b else "#8b93a7"
    icon = _icon(b.get("icon"))
    _unique(conn, "groups", name)
    sort = conn.execute("SELECT coalesce(max(sort), -1) + 1 FROM groups").fetchone()[0]
    gid = conn.execute("INSERT INTO groups(name, colour, icon, sort) VALUES (?,?,?,?)", (name, colour, icon, sort)).lastrowid
    return get_group(conn, gid)


def update_group(conn, gid: int, body: dict) -> dict:
    b = _check_body(body)
    get_group(conn, gid)
    sets: dict = {}
    if "name" in b:
        sets["name"] = _name(b["name"])
        _unique(conn, "groups", sets["name"], gid)
    if "colour" in b:
        sets["colour"] = _colour(b["colour"])
    if "icon" in b:
        sets["icon"] = _icon(b["icon"])
    if "archived" in b:
        sets["archived"] = _bool(b["archived"], "archived")
    if not sets:
        raise ValueError("nothing to change")
    conn.execute(f"UPDATE groups SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), gid))
    if sets.get("archived"):
        conn.execute("UPDATE categories SET group_id = NULL WHERE group_id = ?", (gid,))
    return get_group(conn, gid)


def archive_group(conn, gid: int) -> dict:
    """Archive a group; its categories move to ungrouped (they keep their history)."""
    get_group(conn, gid)
    with db.tx(conn):
        conn.execute("UPDATE groups SET archived = 1 WHERE id = ?", (gid,))
        conn.execute("UPDATE categories SET group_id = NULL WHERE group_id = ?", (gid,))
    return get_group(conn, gid)


# ---------------------------------------------------------------- categories

def create_category(conn, body: dict) -> dict:
    b = _check_body(body)
    name = _name(b.get("name"))
    gid = _group_id(conn, b.get("group_id"))
    kind = _kind(b.get("kind", "expense"))
    colour = _colour(b["colour"]) if "colour" in b else "#8b93a7"
    icon = _icon(b.get("icon"))
    rollover = _bool(b.get("rollover", False), "rollover")
    _unique(conn, "categories", name)
    sort = conn.execute("SELECT coalesce(max(sort), -1) + 1 FROM categories WHERE group_id IS ?", (gid,)).fetchone()[0]
    cid = conn.execute("INSERT INTO categories(group_id, name, kind, colour, icon, sort, rollover) VALUES (?,?,?,?,?,?,?)",
                       (gid, name, kind, colour, icon, sort, rollover)).lastrowid
    return get_category(conn, cid)


def update_category(conn, cid: int, body: dict) -> dict:
    b = _check_body(body)
    cur = get_category(conn, cid)
    sets: dict = {}
    if "name" in b:
        sets["name"] = _name(b["name"])
        _unique(conn, "categories", sets["name"], cid)
    if "group_id" in b:
        sets["group_id"] = _group_id(conn, b["group_id"])
        if sets["group_id"] != cur["group_id"]:
            sets["sort"] = conn.execute("SELECT coalesce(max(sort), -1) + 1 FROM categories WHERE group_id IS ?",
                                        (sets["group_id"],)).fetchone()[0]
    if "kind" in b:
        sets["kind"] = _kind(b["kind"])
    if "colour" in b:
        sets["colour"] = _colour(b["colour"])
    if "icon" in b:
        sets["icon"] = _icon(b["icon"])
    if "rollover" in b:
        sets["rollover"] = _bool(b["rollover"], "rollover")
    if "archived" in b:
        sets["archived"] = _bool(b["archived"], "archived")
    if not sets:
        raise ValueError("nothing to change")
    conn.execute(f"UPDATE categories SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), cid))
    return get_category(conn, cid)


def archive_category(conn, cid: int) -> dict:
    get_category(conn, cid)
    conn.execute("UPDATE categories SET archived = 1 WHERE id = ?", (cid,))
    return get_category(conn, cid)


def require_category(conn, cid, allow_archived: bool = False) -> int:
    """Validate a category id coming from a request (ValueError, so the API answers 400)."""
    cid = _int_id(cid, "category_id")
    r = conn.execute("SELECT archived FROM categories WHERE id = ?", (cid,)).fetchone()
    if not r:
        raise ValueError("no such category")
    if r[0] and not allow_archived:
        raise ValueError("that category is archived")
    return cid


def find_category_by_name(conn, name: str):
    return conn.execute(f"SELECT {_CAT_COLS} FROM categories WHERE name = ? COLLATE NOCASE", (name.strip(),)).fetchone()


# ---------------------------------------------------------------- logos

def _sniff(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def set_logo(conn, cid: int, data: bytes) -> dict:
    get_category(conn, cid)
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("the logo is empty")
    if len(data) > MAX_LOGO:
        raise ValueError("the logo must be 256 KB or smaller")
    mime = _sniff(bytes(data))
    if not mime:
        raise ValueError("the logo must be a PNG, JPEG or WebP image")
    conn.execute("UPDATE categories SET logo = ?, logo_mime = ? WHERE id = ?", (bytes(data), mime, cid))
    return get_category(conn, cid)


def clear_logo(conn, cid: int) -> dict:
    get_category(conn, cid)
    conn.execute("UPDATE categories SET logo = NULL, logo_mime = NULL WHERE id = ?", (cid,))
    return get_category(conn, cid)


def get_logo(conn, cid: int) -> tuple[bytes, str] | None:
    r = conn.execute("SELECT logo, logo_mime FROM categories WHERE id = ?", (cid,)).fetchone()
    if not r or r["logo"] is None:
        return None
    return bytes(r["logo"]), r["logo_mime"]


# ---------------------------------------------------------------- ordering

def move(conn, table: str, item_id: int, direction: str) -> dict:
    """Swap `sort` with the neighbour (same group for categories; archived items are skipped)."""
    if table not in _TABLES:
        raise ValueError("table must be groups or categories")
    if direction not in ("up", "down"):
        raise ValueError("direction must be up or down")
    row = get_group(conn, item_id) if table == "groups" else get_category(conn, item_id)
    if table == "groups":
        ids = [r[0] for r in conn.execute("SELECT id FROM groups WHERE archived = 0 ORDER BY sort, id")]
    else:
        ids = [r[0] for r in conn.execute("SELECT id FROM categories WHERE archived = 0 AND group_id IS ? ORDER BY sort, id",
                                          (row["group_id"],))]
    if item_id not in ids:
        return row
    i = ids.index(item_id)
    j = i - 1 if direction == "up" else i + 1
    if 0 <= j < len(ids):
        ids[i], ids[j] = ids[j], ids[i]
        with db.tx(conn):
            for n, x in enumerate(ids):
                conn.execute(f"UPDATE {table} SET sort = ? WHERE id = ?", (n, x))
    return get_group(conn, item_id) if table == "groups" else get_category(conn, item_id)


# ---------------------------------------------------------------- merge

def merge_category(conn, src_id: int, dst_id: int) -> dict:
    """Move transactions, rules, plan rows, recurring and goals from src to dst, then archive src.

    Plan: for every cycle where either had a plan row, dst gets eff(src) + eff(dst), so budgets add up the same."""
    if src_id == dst_id:
        raise ValueError("cannot merge a category into itself")
    get_category(conn, src_id)
    dst = get_category(conn, dst_id)
    if dst["archived"]:
        raise ValueError("cannot merge into an archived category")
    starts = sorted({r[0] for r in conn.execute("SELECT DISTINCT cycle_start FROM plan WHERE category_id IN (?, ?)",
                                                 (src_id, dst_id))})
    combined = {cs: _plan_amount(conn, src_id, cs) + _plan_amount(conn, dst_id, cs) for cs in starts}
    with db.tx(conn):
        conn.execute("UPDATE transactions SET category_id = ? WHERE category_id = ?", (dst_id, src_id))
        conn.execute("UPDATE rules SET category_id = ? WHERE category_id = ?", (dst_id, src_id))
        conn.execute("UPDATE recurring SET category_id = ? WHERE category_id = ?", (dst_id, src_id))
        conn.execute("UPDATE splits SET category_id = ? WHERE category_id = ?", (dst_id, src_id))
        for key, lj in conn.execute("SELECT merchant_key, lines_json FROM split_templates").fetchall():
            lines = json.loads(lj)
            if any(x["category_id"] == src_id for x in lines):
                for x in lines:
                    x["category_id"] = dst_id if x["category_id"] == src_id else x["category_id"]
                conn.execute("UPDATE split_templates SET lines_json = ? WHERE merchant_key = ?", (json.dumps(lines), key))
        new_goal_cat = dst_id if dst["kind"] == "savings" else None
        conn.execute("UPDATE goals SET category_id = ? WHERE category_id = ?", (new_goal_cat, src_id))
        conn.execute("DELETE FROM plan WHERE category_id = ?", (src_id,))
        for cs, amt in combined.items():
            conn.execute("INSERT INTO plan(cycle_start, category_id, amount_cents) VALUES (?,?,?) "
                         "ON CONFLICT(cycle_start, category_id) DO UPDATE SET amount_cents = excluded.amount_cents",
                         (cs, dst_id, min(amt, MAX_CENTS)))
        conn.execute("UPDATE categories SET archived = 1 WHERE id = ?", (src_id,))
    return get_category(conn, dst_id)


# ---------------------------------------------------------------- plan

def _plan_amount(conn, cid: int, cycle: str) -> int:
    r = conn.execute("SELECT amount_cents FROM plan WHERE category_id = ? AND cycle_start <= ? "
                     "ORDER BY cycle_start DESC LIMIT 1", (cid, cycle)).fetchone()
    return r[0] if r else 0


def set_plan(conn, cycle_start, items, income_cents=None) -> dict:
    """Write budget rows for that cycle only; later cycles without their own row inherit them (carry-forward)."""
    cs = parse_cycle(conn, cycle_start).isoformat()
    if not isinstance(items, list):
        raise ValueError("items must be a list")
    clean: list[tuple[int, int]] = []
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("each item needs category_id and amount_cents")
        cid = require_category(conn, it.get("category_id"))
        clean.append((cid, cents(it.get("amount_cents"))))
    inc = cents(income_cents, "income_cents") if income_cents is not None else None
    with db.tx(conn):
        for cid, amt in clean:
            conn.execute("INSERT INTO plan(cycle_start, category_id, amount_cents) VALUES (?,?,?) "
                         "ON CONFLICT(cycle_start, category_id) DO UPDATE SET amount_cents = excluded.amount_cents",
                         (cs, cid, amt))
        if inc is not None:
            conn.execute("INSERT INTO plan_income(cycle_start, amount_cents) VALUES (?,?) "
                         "ON CONFLICT(cycle_start) DO UPDATE SET amount_cents = excluded.amount_cents", (cs, inc))
    return get_plan(conn, cs)


def get_plan(conn, cycle_start) -> dict:
    cs = _iso(cycle_start)
    return {"cycle": cs, "income_cents": effective_income(conn, cs), "items": effective_plan(conn, cs)}


def effective_plan(conn, cycle_start) -> dict[int, int]:
    q = """SELECT p.category_id, p.amount_cents FROM plan p
           JOIN (SELECT category_id, max(cycle_start) cs FROM plan WHERE cycle_start <= ? GROUP BY category_id) m
             ON m.category_id = p.category_id AND m.cs = p.cycle_start
           JOIN categories c ON c.id = p.category_id AND c.archived = 0 AND c.kind = 'expense'
           WHERE p.amount_cents > 0"""
    return {r[0]: r[1] for r in conn.execute(q, (_iso(cycle_start),))}


def effective_income(conn, cycle_start) -> int:
    r = conn.execute("SELECT amount_cents FROM plan_income WHERE cycle_start <= ? ORDER BY cycle_start DESC LIMIT 1",
                     (_iso(cycle_start),)).fetchone()
    if r:
        return r[0]
    return int(db.get_meta(conn, "default_income_cents") or 0)


# ---------------------------------------------------------------- rollover

MAX_ROLLOVER_CYCLES = 60


def _shift_month(d: date, months: int) -> date:
    m = d.month - 1 + months
    return date(d.year + m // 12, m % 12 + 1, d.day)


def available(conn, cycle_start, spend_fn=None) -> dict[int, dict]:
    """{category_id: {"planned", "carried_in", "available"}} for active expense categories that have a budget or carry.

    Non-rollover: available = planned. Rollover: available(C) = planned(C) + carried_in(C), where
    carried_in(C) = available(P) - spent(P) for the previous cycle P, starting at 0 in the category's first planned
    cycle. Negative carry (overspending) is allowed. Computed on the fly; nothing is stored."""
    from .cycles import cycle_end
    if spend_fn is None:
        from . import reports
        spend_fn = lambda s, e: reports.spend_by_category(conn, s, e)   # noqa: E731
    cs = date.fromisoformat(_iso(cycle_start))
    out: dict[int, dict] = {}
    cats = conn.execute("SELECT id, rollover FROM categories WHERE archived = 0 AND kind = 'expense'").fetchall()
    rows: dict[int, list[tuple[str, int]]] = {}
    for r in conn.execute("SELECT category_id, cycle_start, amount_cents FROM plan ORDER BY cycle_start"):
        rows.setdefault(r[0], []).append((r[1], r[2]))
    spend_cache: dict[date, dict] = {}

    def planned_at(cid: int, c: date) -> int:
        amt = 0
        for s, a in rows.get(cid, []):
            if s <= c.isoformat():
                amt = a
            else:
                break
        return amt

    def spent_at(cid: int, c: date) -> int:
        if c not in spend_cache:
            spend_cache[c] = spend_fn(c, cycle_end(c))
        return spend_cache[c].get(cid, 0)

    for cat in cats:
        cid = cat["id"]
        planned = planned_at(cid, cs)
        carried = 0
        plan_rows = rows.get(cid, [])
        if cat["rollover"] and plan_rows:
            first = date.fromisoformat(plan_rows[0][0])
            if first < cs:
                k = max(first, _shift_month(cs, -MAX_ROLLOVER_CYCLES))
                carry = 0
                while k < cs:
                    avail = planned_at(cid, k) + carry
                    carry = avail - spent_at(cid, k)
                    k = _shift_month(k, 1)
                carried = carry
        if planned > 0 or carried != 0:
            out[cid] = {"planned": planned, "carried_in": carried, "available": planned + carried}
    return out
