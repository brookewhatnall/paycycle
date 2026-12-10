"""Categorisation rules. Order: exact merchant, then longest starts_with, then longest contains, then oldest id.

Also: splits (one payment across several categories) and split templates (same merchant + same amount)."""
import json
from dataclasses import dataclass

from . import catalog, db
from .merchants import merchant_key

STICKY = ("user", "legacy")          # never overwritten by rules


class NotFound(LookupError):
    pass


@dataclass(frozen=True)
class Rule:
    id: int
    match_type: str
    pattern: str
    category_id: int


_RANK = {"merchant": 0, "starts_with": 1, "contains": 2}


def _order(r: Rule):
    return (_RANK[r.match_type], -len(r.pattern), r.id)


def load(conn) -> list[Rule]:
    rs = [Rule(r["id"], r["match_type"], r["pattern"], r["category_id"])
          for r in conn.execute("SELECT id, match_type, pattern, category_id FROM rules")]
    return sorted(rs, key=_order)


def matches(rule: Rule, key: str) -> bool:
    if rule.match_type == "merchant":
        return key == rule.pattern
    if rule.match_type == "starts_with":
        return key.startswith(rule.pattern)
    return rule.pattern in key


def pick(rules: list[Rule], key: str) -> Rule | None:
    return next((r for r in sorted(rules, key=_order) if matches(r, key)), None)


def apply(conn, ids: list[str] | None = None) -> int:
    """(Re)file rows whose category came from a rule or is empty. Returns how many changed."""
    rs = load(conn)
    sql = ("SELECT id, merchant_key, category_id, category_source, rule_id FROM transactions WHERE category_source IN ('none','rule')"
           " AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.txn_id = transactions.id)")      # rules never touch a split row
    args: list = []
    if ids is not None:
        if not ids:
            return 0
        changed = 0
        for i in range(0, len(ids), 500):                       # stay under SQLite's variable limit
            changed += _apply(conn, rs, sql + f" AND id IN ({','.join('?' * len(ids[i:i + 500]))})", list(ids[i:i + 500]))
        return changed
    return _apply(conn, rs, sql, args)


def _apply(conn, rs, sql, args) -> int:
    changed = 0
    for t in conn.execute(sql, args).fetchall():
        r = pick(rs, t["merchant_key"])
        new = (r.category_id, "rule", r.id) if r else (None, "none", None)
        if new != (t["category_id"], t["category_source"], t["rule_id"]):
            conn.execute("UPDATE transactions SET category_id=?, category_source=?, rule_id=? WHERE id=?", (*new, t["id"]))
            changed += 1
    return changed


def upsert_rule(conn, match_type: str, pattern: str, category_id: int, origin: str) -> int:
    if match_type not in _RANK:
        raise ValueError("match_type must be merchant, starts_with or contains")
    if not isinstance(pattern, str):
        raise ValueError("pattern must be text")
    p = merchant_key(pattern)
    if not p:
        raise ValueError("pattern is empty")
    catalog.require_category(conn, category_id)
    conn.execute("INSERT INTO rules(match_type, pattern, category_id, origin, created_at) VALUES (?,?,?,?,?) "
                 "ON CONFLICT(match_type, pattern) DO UPDATE SET category_id = excluded.category_id",
                 (match_type, p, category_id, origin, db.now_iso()))
    return conn.execute("SELECT id FROM rules WHERE match_type=? AND pattern=?", (match_type, p)).fetchone()[0]


def _same_key_ids(conn, key: str) -> list[str]:
    return [r[0] for r in conn.execute("SELECT id FROM transactions WHERE merchant_key = ?", (key,))]


def _set_one(conn, txn_id: str, category_id: int | None, remember: bool) -> dict:
    """set_category without its own transaction (callers wrap it)."""
    t = conn.execute("SELECT merchant_key FROM transactions WHERE id = ?", (txn_id,)).fetchone()
    if not t:
        raise NotFound("no such transaction")
    conn.execute("DELETE FROM splits WHERE txn_id = ?", (txn_id,))       # filing a split row to one category un-splits it
    conn.execute("UPDATE transactions SET category_id=?, category_source=?, rule_id=NULL WHERE id=?",
                 (category_id, "user" if category_id else "none", txn_id))
    rid, also = None, 0
    if remember and category_id:
        rid = upsert_rule(conn, "merchant", t["merchant_key"], category_id, "learned")
        also = apply(conn, ids=_same_key_ids(conn, t["merchant_key"]))
    return {"id": txn_id, "rule_id": rid, "also_filed": also}


def set_category(conn, txn_id: str, category_id: int | None, remember: bool = True) -> dict:
    """File one transaction as the user's choice. remember=True also learns the merchant and re-files its other rows."""
    if category_id is not None:
        catalog.require_category(conn, category_id)
    with db.tx(conn):
        return _set_one(conn, txn_id, category_id, remember)


def set_category_bulk(conn, ids: list[str], category_id: int | None, remember: bool = False) -> dict:
    """File many rows in one transaction; any unknown id rolls the whole batch back."""
    if not isinstance(ids, list) or not ids or len(ids) > 500 or not all(isinstance(i, str) for i in ids):
        raise ValueError("ids must be a list of 1-500 transaction ids")
    if category_id is not None:
        catalog.require_category(conn, category_id)
    also = 0
    with db.tx(conn):
        for i in dict.fromkeys(ids):
            also += _set_one(conn, i, category_id, remember)["also_filed"]
    return {"updated": len(dict.fromkeys(ids)), "also_filed": also}


def file_merchant(conn, key: str, category_id: int) -> dict:
    """Review queue: file every non-sticky row of one merchant and remember it."""
    catalog.require_category(conn, category_id)
    with db.tx(conn):
        rid = upsert_rule(conn, "merchant", key, category_id, "learned")
        n = apply(conn, ids=_same_key_ids(conn, merchant_key(key)))
    return {"rule_id": rid, "filed": n}


def delete_rule(conn, rule_id: int) -> int:
    with db.tx(conn):
        if not conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,)).rowcount:
            raise NotFound("no such rule")
        conn.execute("UPDATE transactions SET category_source='none', category_id=NULL WHERE rule_id IS NULL AND category_source='rule'"
                     " AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.txn_id = transactions.id)")
        return apply(conn)


def list_rules(conn) -> list[dict]:
    q = """SELECT r.id, r.match_type, r.pattern, r.category_id, r.origin, r.created_at, c.name category_name,
                  (SELECT count(*) FROM transactions t WHERE t.rule_id = r.id) files_now
           FROM rules r LEFT JOIN categories c ON c.id = r.category_id ORDER BY r.match_type, r.pattern"""
    return [dict(r) for r in conn.execute(q)]


# ---------------------------------------------------------------- splits

MAX_NOTE = 200


def _net(conn, txn_id: str):
    t = conn.execute("SELECT merchant_key, amount_cents - fee_cents net FROM transactions WHERE id = ?", (txn_id,)).fetchone()
    if not t:
        raise NotFound("no such transaction")
    return t


def _clean_lines(conn, lines, net: int) -> list[dict]:
    if not isinstance(lines, list) or not 2 <= len(lines) <= 10:
        raise ValueError("a split needs 2-10 lines")
    out = []
    for ln in lines:
        if not isinstance(ln, dict):
            raise ValueError("each line needs category_id and amount_cents")
        cid = catalog.require_category(conn, ln.get("category_id"))
        amt = ln.get("amount_cents")
        if isinstance(amt, bool) or not isinstance(amt, int) or amt == 0 or abs(amt) > catalog.MAX_CENTS:
            raise ValueError("each line needs a non-zero whole number of cents")
        note = ln.get("note") or ""
        if not isinstance(note, str) or len(note.strip()) > MAX_NOTE:
            raise ValueError("a line note must be text of at most 200 characters")
        out.append({"category_id": cid, "amount_cents": amt, "note": note.strip()})
    total = sum(x["amount_cents"] for x in out)
    if total != net:
        raise ValueError(f"split lines add up to {total} cents but the payment is {net} cents")
    return out


def _write_split(conn, txn_id: str, lines: list[dict], source: str) -> None:
    conn.execute("DELETE FROM splits WHERE txn_id = ?", (txn_id,))
    for n, x in enumerate(lines, start=1):
        conn.execute("INSERT INTO splits(txn_id, line, category_id, amount_cents, note) VALUES (?,?,?,?,?)",
                     (txn_id, n, x["category_id"], x["amount_cents"], x["note"]))
    conn.execute("UPDATE transactions SET category_id = NULL, category_source = ?, rule_id = NULL WHERE id = ?", (source, txn_id))


def set_split(conn, txn_id: str, lines: list, remember: bool = True) -> dict:
    """Replace a transaction's split lines (amounts in the transaction's sign, summing to amount - fee).

    An empty list removes the split (the row is then re-filed by rules). remember=True stores the shape as the
    merchant's split template, so future imports of the same merchant AND the same amount get it automatically."""
    t = _net(conn, txn_id)
    with db.tx(conn):
        if not lines:
            conn.execute("DELETE FROM splits WHERE txn_id = ?", (txn_id,))
            conn.execute("UPDATE transactions SET category_id = NULL, category_source = 'none', rule_id = NULL WHERE id = ?",
                         (txn_id,))
            if remember:
                conn.execute("DELETE FROM split_templates WHERE merchant_key = ?", (t["merchant_key"],))
            apply(conn, ids=[txn_id])
            return {"id": txn_id, "split": None}
        clean = _clean_lines(conn, lines, t["net"])
        _write_split(conn, txn_id, clean, "user")
        if remember:
            conn.execute("INSERT INTO split_templates(merchant_key, lines_json) VALUES (?, ?) "
                         "ON CONFLICT(merchant_key) DO UPDATE SET lines_json = excluded.lines_json",
                         (t["merchant_key"], json.dumps(clean)))
    return {"id": txn_id, "split": get_split(conn, txn_id)}


def get_split(conn, txn_id: str) -> list[dict] | None:
    rows = [dict(r) for r in conn.execute("SELECT line, category_id, amount_cents, note FROM splits WHERE txn_id = ? ORDER BY line",
                                          (txn_id,))]
    return rows or None


def splits_for(conn, ids: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in conn.execute(f"SELECT txn_id, line, category_id, amount_cents, note FROM splits "
                              f"WHERE txn_id IN ({','.join('?' * len(chunk))}) ORDER BY txn_id, line", chunk):
            out.setdefault(r["txn_id"], []).append({k: r[k] for k in ("line", "category_id", "amount_cents", "note")})
    return out


def apply_templates(conn, ids: list[str]) -> int:
    """Split new, not-yet-filed rows whose merchant has a template with exactly the same total. Returns how many."""
    if not ids:
        return 0
    done = 0
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = (f"SELECT t.id, t.amount_cents - t.fee_cents net, st.lines_json FROM transactions t "
             f"JOIN split_templates st ON st.merchant_key = t.merchant_key "
             f"WHERE t.id IN ({','.join('?' * len(chunk))}) AND t.category_source IN ('none','rule') "
             f"AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.txn_id = t.id)")
        for r in conn.execute(q, chunk).fetchall():
            lines = json.loads(r["lines_json"])
            if sum(x["amount_cents"] for x in lines) != r["net"]:
                continue                                             # a different amount: left for review
            live = {x[0] for x in conn.execute("SELECT id FROM categories WHERE archived = 0")}
            if any(x["category_id"] not in live for x in lines):
                continue
            _write_split(conn, r["id"], lines, "rule")
            done += 1
    return done
