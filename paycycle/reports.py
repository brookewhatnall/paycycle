"""Read-only reports: summary (Overview payload), daily spend, trends, transaction list, review queue.

Spending = the negated net (amount - fee) of expense-kind rows plus uncategorised outflows, EUR only,
counted products only (default: Current). Refunds in an expense category reduce it. Transfers, income and
savings never count as spending.
"""
from datetime import date, timedelta

from . import catalog, db, rules
from .cycles import cycle_day, cycle_end, cycle_label, cycle_start, next_cycle_start, prev_cycle_start, recent_cycles

MAX_CYCLES_LISTED = 36


def _products(conn):
    p = db.counted_products(conn)
    return p, ",".join("?" * len(p))


def spend_by_category(conn, start: date, end: date) -> dict[int | None, int]:
    p, ph = _products(conn)
    q = f"""SELECT l.category_id cid, -SUM(l.net_cents) spent
            FROM ledger l LEFT JOIN categories c ON c.id = l.category_id
            WHERE l.date BETWEEN ? AND ? AND l.currency = 'EUR' AND l.product IN ({ph})
              AND (c.kind = 'expense' OR (l.category_id IS NULL AND l.net_cents < 0))
            GROUP BY l.category_id"""
    return {r["cid"]: r["spent"] for r in conn.execute(q, (start.isoformat(), end.isoformat(), *p))}


def daily_spend(conn, start: date, end: date, category_ids: list[int] | None = None) -> list[int]:
    """One number per day of [start, end], in cents (refund-heavy days can be negative)."""
    p, ph = _products(conn)
    extra, args = "", []
    if category_ids is not None:
        if not category_ids:
            return [0] * ((end - start).days + 1)
        extra = f" AND l.category_id IN ({','.join('?' * len(category_ids))})"
        args = category_ids
    q = f"""SELECT l.date d, -SUM(l.net_cents) s
            FROM ledger l LEFT JOIN categories c ON c.id = l.category_id
            WHERE l.date BETWEEN ? AND ? AND l.currency = 'EUR' AND l.product IN ({ph})
              AND (c.kind = 'expense' OR (l.category_id IS NULL AND l.net_cents < 0)){extra}
            GROUP BY l.date"""
    by = {r["d"]: r["s"] for r in conn.execute(q, (start.isoformat(), end.isoformat(), *p, *args))}
    n = (end - start).days + 1
    return [by.get((start + timedelta(days=i)).isoformat(), 0) for i in range(n)]


def kind_totals(conn, start: date, end: date) -> dict[str, int]:
    """income (positive in), saved (positive = moved to savings, net; negative when more came back) for the cycle."""
    p, ph = _products(conn)
    q = f"""SELECT c.kind k, SUM(l.net_cents) net FROM ledger l JOIN categories c ON c.id = l.category_id
            WHERE l.date BETWEEN ? AND ? AND l.currency = 'EUR' AND l.product IN ({ph}) AND c.kind IN ('income','savings')
            GROUP BY c.kind"""
    rows = {r["k"]: r["net"] for r in conn.execute(q, (start.isoformat(), end.isoformat(), *p))}
    return {"income": rows.get("income", 0), "saved": -rows.get("savings", 0)}


# ---------------------------------------------------------------- helpers

def start_day(conn) -> int:
    return catalog.cycle_start_day(conn)


def resolve_cycle(conn, cycle: date | None, today: date) -> date:
    """The cycle containing `cycle` (any date inside it is accepted), else the one containing today."""
    return cycle_start(cycle or today, start_day(conn))


def coverage_until(conn) -> date | None:
    r = conn.execute("SELECT max(date) FROM transactions").fetchone()[0]
    return date.fromisoformat(r) if r else None


def _counts_by_category(conn, start: date, end: date) -> dict[int | None, int]:
    p, ph = _products(conn)
    q = f"""SELECT category_id cid, count(*) n FROM ledger
            WHERE date BETWEEN ? AND ? AND currency = 'EUR' AND product IN ({ph}) GROUP BY category_id"""
    return {r["cid"]: r["n"] for r in conn.execute(q, (start.isoformat(), end.isoformat(), *p))}


def _non_eur_count(conn, start: date, end: date) -> int:
    return conn.execute("SELECT count(*) FROM transactions WHERE date BETWEEN ? AND ? AND currency != 'EUR'",
                        (start.isoformat(), end.isoformat())).fetchone()[0]


def budgets(conn, cs: date) -> dict[int, dict]:
    """{category_id: {"planned", "carried_in", "available"}} for expense categories with a budget (rollover-aware)."""
    return catalog.available(conn, cs, spend_fn=lambda s, e: spend_by_category(conn, s, e))


def _cycle_list(conn, current: date, viewing: date) -> list[dict]:
    sd = start_day(conn)
    r = conn.execute("SELECT min(date) FROM transactions").fetchone()[0]
    first = cycle_start(date.fromisoformat(r), sd) if r else current
    last = max(current, viewing)
    first = min(first, viewing)
    out = []
    c = last
    while c >= first and len(out) < MAX_CYCLES_LISTED:
        out.append(c)
        c = prev_cycle_start(c)
    return [{"start": x.isoformat(), "label": cycle_label(x)} for x in reversed(out)]


def due_in_window(conn, after: date, until: date) -> list[dict]:
    """Confirmed recurring payments with a due date in (after, until]; next_due is projected forward by cadence."""
    out = []
    for r in conn.execute("SELECT * FROM recurring WHERE status = 'confirmed'"):
        d = date.fromisoformat(r["next_due"])
        step = timedelta(days=max(int(r["cadence_days"]), 1))
        while d <= after:
            d += step
        n = 0
        first = d
        while d <= until:
            n += 1
            d += step
        if n:
            out.append({"merchant_key": r["merchant_key"], "label": r["label"], "kind": r["kind"],
                        "next_due": first.isoformat(), "typical_cents": r["typical_cents"], "varies": bool(r["varies"]),
                        "category_id": r["category_id"], "occurrences": n})
    return sorted(out, key=lambda x: (x["next_due"], x["label"]))


# ---------------------------------------------------------------- summary

def summary(conn, cycle: date | None, today: date) -> dict:
    sd = start_day(conn)
    start = resolve_cycle(conn, cycle, today)
    end = cycle_end(start)
    days = (end - start).days + 1
    current = cycle_start(today, sd)
    cov = coverage_until(conn)
    upto = min(today, end, cov) if cov else min(today, end)
    day = max(0, min(days, cycle_day(upto, start)))
    pstart = prev_cycle_start(start)
    pend = cycle_end(pstart)
    psame_end = pstart + timedelta(days=day - 1)

    spent = spend_by_category(conn, start, end)
    prev_full = spend_by_category(conn, pstart, pend)
    prev_same = spend_by_category(conn, pstart, psame_end) if day > 0 else {}
    counts = _counts_by_category(conn, start, end)
    bud = budgets(conn, start)

    tree = catalog.list_tree(conn, include_archived=True)
    groups_out, ungrouped_out = [], []

    def cat_obj(c) -> dict | None:
        cid = c["id"]
        b = bud.get(cid, {"planned": 0, "carried_in": 0, "available": 0})
        o = {"id": cid, "name": c["name"], "colour": c["colour"], "icon": c["icon"], "has_logo": c["has_logo"],
             "kind": c["kind"], "spent": spent.get(cid, 0), "budget": b["available"],
             "prev_same_day": prev_same.get(cid, 0), "prev_full": prev_full.get(cid, 0), "count": counts.get(cid, 0),
             "rollover": c["rollover"], "planned": b["planned"], "carried_in": b["carried_in"]}
        if not (o["spent"] or o["budget"] or o["prev_full"] or o["prev_same_day"] or b["planned"] or b["carried_in"]):
            return None
        return o

    for g in tree["groups"]:
        cats = [o for o in (cat_obj(c) for c in g["categories"]) if o]
        if not cats:
            continue
        groups_out.append({"id": g["id"], "name": g["name"], "colour": g["colour"], "icon": g["icon"],
                           "spent": sum(c["spent"] for c in cats), "budget": sum(c["budget"] for c in cats),
                           "prev_same_day": sum(c["prev_same_day"] for c in cats),
                           "prev_full": sum(c["prev_full"] for c in cats), "categories": cats})
    ungrouped_out = [o for o in (cat_obj(c) for c in tree["ungrouped"]) if o]

    budgeted = sum(b["available"] for b in bud.values())
    planned = sum(b["planned"] for b in bud.values())
    carried = sum(b["carried_in"] for b in bud.values())
    total_spent = sum(spent.values())
    spent_budgeted = sum(spent.get(cid, 0) for cid in bud)
    left = budgeted - spent_budgeted

    after = cov if cov else start - timedelta(days=1)
    upcoming = due_in_window(conn, max(after, start - timedelta(days=1)), end)
    bills_due = sum(u["typical_cents"] * u["occurrences"] for u in upcoming)
    # Bills filed under a budgeted category are already reserved inside `left`; only subtract the rest.
    bills_unbudgeted = sum(u["typical_cents"] * u["occurrences"] for u in upcoming if u["category_id"] not in bud)
    safe = left - bills_unbudgeted
    days_left = 0 if today > end else (end - max(today, start)).days + 1
    per_day = max(safe, 0) // days_left if days_left else 0

    kt = kind_totals(conn, start, end)
    unc_count = counts.get(None, 0)
    totals = {
        "spent": total_spent, "spent_budgeted": spent_budgeted, "spent_unbudgeted": total_spent - spent_budgeted,
        "spent_prev_same_day": sum(prev_same.values()),
        "spent_prev_full": sum(prev_full.values()),
        "budgeted": budgeted, "planned": planned, "carried_in": carried,
        "left": left, "bills_due": bills_due, "bills_due_unbudgeted": bills_unbudgeted,
        "safe_to_spend": safe, "per_day": per_day, "days_left": days_left,
        "income": kt["income"], "income_planned": catalog.effective_income(conn, start), "saved": kt["saved"],
        "uncategorized_count": unc_count, "non_eur_count": _non_eur_count(conn, start, end),
    }
    from . import goals as goals_mod                      # local import: goals imports reports helpers
    return {
        "cycle": {"start": start.isoformat(), "end": end.isoformat(), "label": cycle_label(start), "day": day,
                  "days": days, "is_current": start == current,
                  "coverage_until": cov.isoformat() if cov else None, "partial": cov is None or end > cov},
        "prev": {"start": pstart.isoformat(), "label": cycle_label(pstart)},
        "cycles": _cycle_list(conn, current, start),
        "totals": totals,
        "groups": groups_out,
        "ungrouped": ungrouped_out,
        "uncategorized": {"spent": spent.get(None, 0), "count": unc_count},
        "daily": {"this": daily_spend(conn, start, end), "prev": daily_spend(conn, pstart, pend)},
        "upcoming": [{k: u[k] for k in ("merchant_key", "label", "kind", "next_due", "typical_cents", "varies")}
                     for u in upcoming],
        "goals": goals_mod.summary_goals(conn, today),
    }


# ---------------------------------------------------------------- trends

def trends(conn, n: int = 6, category_id: int | None = None, group_id: int | None = None,
           today: date | None = None) -> dict:
    if isinstance(n, bool) or not isinstance(n, int) or not 2 <= n <= 24:
        raise ValueError("n must be 2-24")
    today = today or date.today()
    cov = coverage_until(conn)
    if category_id is not None:
        catalog.get_category(conn, category_id)
        ids = [category_id]
    elif group_id is not None:
        catalog.get_group(conn, group_id)
        ids = [r[0] for r in conn.execute("SELECT id FROM categories WHERE group_id = ?", (group_id,))]
    else:
        ids = None
    group_of = {r[0]: r[1] for r in conn.execute("SELECT id, group_id FROM categories")}
    out = []
    for cs in recent_cycles(cycle_start(today, start_day(conn)), n):
        ce = cycle_end(cs)
        sp = spend_by_category(conn, cs, ce)
        bud = budgets(conn, cs)
        row = {"start": cs.isoformat(), "label": cycle_label(cs), "partial": cov is None or ce > cov}
        if ids is None:
            row["spent"] = sum(sp.values())
            row["budget"] = sum(b["available"] for b in bud.values())
            by: dict[str, int] = {}
            for cid, v in sp.items():
                key = "uncategorized" if cid is None else (str(group_of.get(cid)) if group_of.get(cid) else "ungrouped")
                by[key] = by.get(key, 0) + v
            row["by_group"] = by
        else:
            row["spent"] = sum(sp.get(i, 0) for i in ids)
            row["budget"] = sum(bud[i]["available"] for i in ids if i in bud)
        out.append(row)
    return {"cycles": out}


# ---------------------------------------------------------------- transaction list / review queue

def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def transactions(conn, cycle: date | None = None, q: str = "", category_id: int | None = None,
                 uncategorized: bool = False, day: date | None = None, limit: int = 100, offset: int = 0) -> dict:
    p = db.counted_products(conn)
    where, args = [], []
    if cycle is not None:
        cs = cycle_start(cycle, start_day(conn))
        where.append("t.date BETWEEN ? AND ?"); args += [cs.isoformat(), cycle_end(cs).isoformat()]
    if day is not None:
        where.append("t.date = ?"); args.append(day.isoformat())
    if q:
        where.append("t.description LIKE ? ESCAPE '\\'"); args.append(_like(q.strip()))
    if uncategorized:
        where.append("t.category_id IS NULL AND NOT EXISTS (SELECT 1 FROM splits s WHERE s.txn_id = t.id)")
    elif category_id is not None:
        where.append("(t.category_id = ? OR EXISTS (SELECT 1 FROM splits s WHERE s.txn_id = t.id AND s.category_id = ?))")
        args += [category_id, category_id]
    w = (" WHERE " + " AND ".join(where)) if where else ""
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    total = conn.execute(f"SELECT count(*) FROM transactions t{w}", args).fetchone()[0]
    rows = conn.execute(
        f"""SELECT t.id, t.date, t.started_at, t.description, t.merchant_key, t.type, t.amount_cents, t.fee_cents,
                   t.currency, t.product, t.state, t.category_id, t.category_source, t.note
            FROM transactions t{w} ORDER BY t.date DESC, t.started_at DESC, t.id LIMIT ? OFFSET ?""",
        (*args, limit, offset)).fetchall()
    sp = rules.splits_for(conn, [r["id"] for r in rows])
    out = []
    for r in rows:
        d = dict(r)
        d.pop("started_at")
        d["counted"] = r["currency"] == "EUR" and r["product"] in p and not (r["amount_cents"] == 0 and r["fee_cents"] == 0)
        d["split"] = sp.get(r["id"])
        out.append(d)
    return {"total": total, "rows": out}


def review_queue(conn) -> list[dict]:
    """Uncategorised counted rows grouped by merchant. Split rows and zero rows never appear (they are not in `ledger`
    as uncategorised). total_cents is the signed net (negative = money out)."""
    p, ph = _products(conn)
    q = f"""SELECT l.merchant_key, count(*) n, SUM(l.net_cents) total, min(l.date) first, max(l.date) last,
                   (SELECT t2.description FROM transactions t2 WHERE t2.merchant_key = l.merchant_key
                      ORDER BY t2.date DESC, t2.started_at DESC LIMIT 1) label
            FROM ledger l
            WHERE l.category_id IS NULL AND l.is_split = 0 AND l.currency = 'EUR' AND l.product IN ({ph})
            GROUP BY l.merchant_key"""
    rows = [{"merchant_key": r["merchant_key"], "label": r["label"], "count": r["n"], "total_cents": r["total"],
             "first": r["first"], "last": r["last"]} for r in conn.execute(q, p)]
    return sorted(rows, key=lambda x: (-x["count"], -abs(x["total_cents"]), x["merchant_key"]))
