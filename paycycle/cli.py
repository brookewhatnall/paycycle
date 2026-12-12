"""`paycycle` command line. Plain text by default, JSON with --json.

Exit codes: 0 ok, 1 file/format problem, 2 bad input (unknown category, bad date, ...).
"""
import argparse
import difflib
import ipaddress
import json
import os
import sys
from datetime import date
from pathlib import Path

from . import catalog, db, digest as digest_mod, goals, importer, recurring, reports, rules
from .cycles import cycle_label
from .money import fmt_eur
from .revolut import RevolutFormatError


class UserError(Exception):
    pass


def _out(args, data, text: str) -> None:
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1, default=str))
    else:
        print(text)


def _date_arg(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise UserError(f"not a date: {s!r} (use YYYY-MM-DD)") from None


def _category_by_name(conn, name: str) -> dict:
    r = catalog.find_category_by_name(conn, name)
    if r and not r["archived"]:
        return dict(r)
    names = [x[0] for x in conn.execute("SELECT name FROM categories WHERE archived = 0 ORDER BY name")]
    close = difflib.get_close_matches(name, names, n=5, cutoff=0.5) or names
    hint = ("Did you mean: " + ", ".join(close)) if close else "There are no categories yet."
    raise UserError(f"no category named {name!r}. {hint}")


# ---------------------------------------------------------------- commands

def cmd_import(conn, args):
    p = Path(args.file).expanduser()
    if not p.is_file():
        raise UserError(f"no such file: {p}")
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    out = importer.import_csv(conn, text, p.name, "chat", today=date.today())
    _out(args, out, importer.summary_line(out))


def cmd_summary(conn, args):
    s = reports.summary(conn, _date_arg(args.cycle), today=date.today())
    t, c = s["totals"], s["cycle"]
    cov = f" (data up to {c['coverage_until']})" if c["coverage_until"] else " (no statements imported yet)"
    lines = [f"{c['label']} · day {c['day']} of {c['days']}" + (cov if c["partial"] else "")]
    lines.append(f"Total spent {fmt_eur(t['spent'])} · last cycle at this point {fmt_eur(t['spent_prev_same_day'])}"
                 f" · full last cycle {fmt_eur(t['spent_prev_full'])}")
    if t["budgeted"] or t["planned"] or t["carried_in"]:
        carry = f" ({fmt_eur(t['planned'])} planned, {fmt_eur(t['carried_in'])} rollover)" if t["carried_in"] else ""
        lines.append(f"{fmt_eur(t['spent_budgeted'])} spent in budgeted categories · "
                     f"{fmt_eur(t['spent_unbudgeted'])} spent outside budgets (including uncategorised spending)")
        lines.append(f"{fmt_eur(t['budgeted'])} available{carry} · {fmt_eur(t['left'])} left in budgets")
        if c["is_current"]:
            lines.append(f"{fmt_eur(t['bills_due'])} in bills still due, {fmt_eur(t['bills_due_unbudgeted'])} outside budgets · "
                         f"{fmt_eur(t['safe_to_spend'])} left after bills outside budgets "
                         f"({fmt_eur(t['per_day'])}/day for {t['days_left']} days). This is not a bank balance.")
    else:
        lines.append("No budget set for this cycle")
    lines.append(f"Income {fmt_eur(t['income'])} (planned {fmt_eur(t['income_planned'])}) · moved to savings {fmt_eur(t['saved'])}")
    if t["uncategorized_count"]:
        lines.append(f"{t['uncategorized_count']} payments need a category (budget review)")
    if t["non_eur_count"]:
        lines.append(f"{t['non_eur_count']} non-EUR rows not in totals")
    for g in s["groups"]:
        lines.append(f"  {g['name']}: {fmt_eur(g['spent'])} of {fmt_eur(g['budget'])} (last cycle same day {fmt_eur(g['prev_same_day'])})")
        for cat in g["categories"]:
            lines.append(f"    {cat['name']}: {fmt_eur(cat['spent'])} of {fmt_eur(cat['budget'])}")
    for cat in s["ungrouped"]:
        lines.append(f"  {cat['name']}: {fmt_eur(cat['spent'])} of {fmt_eur(cat['budget'])} (last cycle same day {fmt_eur(cat['prev_same_day'])})")
    if s["uncategorized"]["count"]:
        lines.append(f"  Uncategorised: {fmt_eur(s['uncategorized']['spent'])} ({s['uncategorized']['count']} rows)")
    _out(args, s, "\n".join(lines))


def cmd_review(conn, args):
    rows = reports.review_queue(conn)
    text = "\n".join(f"{r['merchant_key']}\t{r['label']}\t{r['count']}x\t{fmt_eur(r['total_cents'])}\t{r['first']}..{r['last']}"
                     for r in rows) or "Nothing to review."
    _out(args, rows, text)


def cmd_file(conn, args):
    cat = _category_by_name(conn, args.category)
    out = rules.file_merchant(conn, args.merchant_key, cat["id"])
    _out(args, {**out, "category": cat["name"]}, f"Filed {out['filed']} payments from {args.merchant_key!r} under {cat['name']}.")


def cmd_categories(conn, args):
    tree = catalog.list_tree(conn)
    cs = reports.resolve_cycle(conn, None, date.today())
    bud = reports.budgets(conn, cs)
    lines = [f"Budgets for {cycle_label(cs)}"]

    def line(c, indent):
        kind = "" if c["kind"] == "expense" else f" [{c['kind']}]"
        b = bud.get(c["id"])
        amount = f" · budget {fmt_eur(b['available'])}" + (f" (carried {fmt_eur(b['carried_in'])})" if b["carried_in"] else "") if b else ""
        return f"{indent}{c['name']}{kind}{amount}" + (" · rollover" if c["rollover"] else "")
    for g in tree["groups"]:
        lines.append(f"{g['name']}")
        lines += [line(c, "  ") for c in g["categories"]]
    if tree["ungrouped"]:
        lines.append("Ungrouped")
        lines += [line(c, "  ") for c in tree["ungrouped"]]
    _out(args, {"tree": tree, "budgets": {str(k): v for k, v in bud.items()}}, "\n".join(lines))


def cmd_recurring(conn, args):
    data = recurring.list_all(conn)
    tracked = [r for r in data["rows"] if r["status"] == "confirmed"]
    suggested = [r for r in data["rows"] if r["status"] == "detected"]

    def fmt(r):
        return (f"  {r['label']} ({r['kind']}) every {r['cadence_days']} days · {'about ' if r['varies'] else ''}"
                f"{fmt_eur(r['typical_cents'])} · next {r['next_due']} · key {r['merchant_key']}")
    lines = ["Tracked:"] + ([fmt(r) for r in tracked] or ["  none"]) + ["Suggested:"] + ([fmt(r) for r in suggested] or ["  none"])
    _out(args, data, "\n".join(lines))


def cmd_transactions(conn, args):
    cid = _category_by_name(conn, args.category)["id"] if args.category else None
    if not 1 <= args.limit <= 200:
        raise UserError("--limit must be 1-200")
    data = reports.transactions(conn, cycle=_date_arg(args.cycle), q=args.q or "", category_id=cid, limit=args.limit)
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM categories")}
    lines = []
    for r in data["rows"]:
        if r["split"]:
            cat = "split: " + ", ".join(f"{names.get(x['category_id'], '?')} {fmt_eur(x['amount_cents'])}" for x in r["split"])
        else:
            cat = names.get(r["category_id"], "uncategorised")
        tag = "" if r["counted"] else " (not in totals)"
        cur = "" if r["currency"] == "EUR" else f" {r['currency']}"
        lines.append(f"{r['date']}  {fmt_eur(r['amount_cents'] - r['fee_cents'])}{cur}  {r['description']}  [{cat}]{tag}")
    lines.append(f"{len(data['rows'])} of {data['total']} shown")
    _out(args, data, "\n".join(lines))


def cmd_backup(conn, args):
    p = db.backup(conn)
    _out(args, {"path": str(p)}, str(p))


def cmd_goals(conn, args):
    rows = goals.list_goals(conn, date.today())
    lines = []
    for g in rows:
        s = f"{g['name']}: {fmt_eur(g['saved_cents'])} of {fmt_eur(g['target_cents'])}"
        if g["done"]:
            s += " · done"
        elif g["target_date"]:
            s += (f" · {fmt_eur(g['per_cycle_needed'])} a cycle to reach it by {g['target_date']}"
                  f" · this cycle {fmt_eur(g['this_cycle_cents'])} ({'on track' if g['on_track'] else 'behind'})")
        else:
            s += f" · {fmt_eur(g['remaining_cents'])} to go"
        lines.append(s)
    _out(args, rows, "\n".join(lines) or "No goals yet.")


def cmd_digest(conn, args):
    text = digest_mod.digest(conn, date.today())
    _out(args, {"text": text}, text)


def cmd_serve(args) -> int:
    import uvicorn
    from .web import create_app
    if not _is_loopback(args.host):
        print(f"paycycle: warning: listening on {args.host}. Paycycle has no login; anyone who can reach this port "
              "can read and change your budget. Put it behind your own auth or VPN.", file=sys.stderr)
    print(f"Paycycle on http://{_url_host(args.host)}:{args.port}/  (database: {db.default_path()})", file=sys.stderr)
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning", proxy_headers=False)
    return 0


def cmd_serve_demo(args) -> int:
    import tempfile
    import uvicorn
    from . import demo
    from .web import create_app

    if not 1 <= args.port <= 65535:
        print("paycycle: demo port must be 1–65535", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="paycycle-demo-") as folder:
        path = Path(folder) / "demo.db"
        demo.create(path)
        previous = os.environ.get("PAYCYCLE_DB")
        os.environ["PAYCYCLE_DB"] = str(path)
        try:
            print(f"Paycycle demo (fictional data): http://127.0.0.1:{args.port}/", file=sys.stderr)
            uvicorn.run(create_app(extra_hosts="", demo_mode=True), host="127.0.0.1", port=args.port,
                        log_level="warning", proxy_headers=False)
        finally:
            if previous is None:
                os.environ.pop("PAYCYCLE_DB", None)
            else:
                os.environ["PAYCYCLE_DB"] = previous
    return 0


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def cmd_demo(args) -> int:
    from . import demo
    path = db.default_path()
    try:
        out = demo.create(path, force=args.force, payday=args.payday)
    except FileExistsError as e:
        print(f"paycycle: {e}", file=sys.stderr)
        return 2
    _out(args, {**out, "path": str(path)},
         f"Demo budget written to {path}\n{out['transactions']} transactions over {out['cycles']} pay cycles "
         f"(payday on day {out['payday']}), {out['to_review']} merchants left to review.\nNext: paycycle serve")
    return 0


NO_DB = {"serve": cmd_serve, "demo": cmd_demo, "serve-demo": cmd_serve_demo}

COMMANDS = {"import": cmd_import, "summary": cmd_summary, "review": cmd_review, "file": cmd_file,
            "categories": cmd_categories, "recurring": cmd_recurring, "transactions": cmd_transactions,
            "backup": cmd_backup, "goals": cmd_goals, "digest": cmd_digest}


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print JSON")
    common.add_argument("--db", default=argparse.SUPPRESS, metavar="PATH",
                        help="database file (default: $PAYCYCLE_DB or ~/.local/share/paycycle/paycycle.db)")
    ap = argparse.ArgumentParser(prog="paycycle", description="Paycycle: a budget that runs from payday to payday.",
                                 parents=[common])
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")
    p = sub.add_parser("import", parents=[common], help="import a Revolut CSV statement")
    p.add_argument("file")
    p = sub.add_parser("summary", parents=[common], help="this cycle's numbers")
    p.add_argument("--cycle")
    sub.add_parser("review", parents=[common], help="merchants that still need a category")
    p = sub.add_parser("file", parents=[common], help="file every payment of a merchant under a category and remember it")
    p.add_argument("merchant_key")
    p.add_argument("category")
    sub.add_parser("categories", parents=[common], help="groups, categories and current budgets")
    sub.add_parser("recurring", parents=[common], help="tracked and suggested recurring payments")
    p = sub.add_parser("transactions", parents=[common], help="list transactions")
    p.add_argument("--cycle")
    p.add_argument("--category")
    p.add_argument("--q")
    p.add_argument("--limit", type=int, default=30)
    sub.add_parser("backup", parents=[common], help="make a DB backup and print its path")
    sub.add_parser("goals", parents=[common], help="savings goals")
    sub.add_parser("digest", parents=[common], help="the weekly digest text")
    p = sub.add_parser("serve", parents=[common], help="run the web app")
    p.add_argument("--host", default=os.environ.get("PAYCYCLE_HOST", "127.0.0.1"), help="address to listen on (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=os.environ.get("PAYCYCLE_PORT", "8780"), help="port (default 8780)")
    p = sub.add_parser("serve-demo", help="try Paycycle on localhost with a temporary fictional budget")
    p.add_argument("--port", type=int, default=8781, help="loopback port (default 8781)")
    p = sub.add_parser("demo", parents=[common], help="create a database filled with made-up demo data")
    p.add_argument("--force", action="store_true", help="replace an existing database")
    p.add_argument("--payday", type=int, metavar="DAY",
                   help="cycle start day 1-28 (default: one that puts today about two-thirds into a cycle)")
    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.json = getattr(args, "json", False)
    if args.cmd == "serve-demo" and getattr(args, "db", None) is not None:
        parser.error("serve-demo does not take --db")
    if getattr(args, "db", None):
        os.environ["PAYCYCLE_DB"] = str(Path(args.db).expanduser().resolve())
    if args.cmd in NO_DB:
        return NO_DB[args.cmd](args)
    conn = db.connect()
    try:
        COMMANDS[args.cmd](conn, args)
        return 0
    except UserError as e:
        print(f"paycycle: {e}", file=sys.stderr)
        return 2
    except RevolutFormatError as e:
        print(f"paycycle: {e}", file=sys.stderr)
        return 1
    except (ValueError, LookupError) as e:
        print(f"paycycle: {str(e).strip(chr(39))}", file=sys.stderr)
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
