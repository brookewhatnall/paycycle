"""`paycycle demo`: a database full of made-up data, built through the same code paths as a real import.

Everything here is synthetic: fictional merchants, round-number salary, seeded random amounts. The data runs from
five cycles back up to yesterday. Older cycles are imported first and filed by hand (which teaches the rules), then the
current cycle is imported as a second statement so the learned rules and split template file it automatically.
"""
import csv
import io
import os
import random
import struct
import zlib
from datetime import date, datetime, timedelta
from pathlib import Path

from . import catalog, db, goals, importer, recurring, rules
from .cycles import cycle_day, cycle_start, prev_cycle_start

SEED = 20261128
HEAD = ["Type", "Product", "Started Date", "Completed Date", "Description", "Amount", "Fee", "Currency", "State", "Balance"]

GROUPS = [("Home", "#8fd3ff", "🏠"), ("Food", "#ffb86b", "🍜"), ("Getting around", "#a78bfa", "🚆"),
          ("Fun", "#f0abfc", "🎉"), ("Health", "#7df0a6", "❤️"), ("Money in & moves", "#94a3b8", "💶")]
# name, group, kind, colour, icon, rollover
CATEGORIES = [
    ("Rent", "Home", "expense", "#5b8def", "🏠", False), ("Energy", "Home", "expense", "#8fd3ff", "💡", False),
    ("Internet & phone", "Home", "expense", "#4fd1c5", "📶", False),
    ("Groceries", "Food", "expense", "#ffb86b", "🛒", True), ("Eating out", "Food", "expense", "#ff7d9d", "🍽️", True),
    ("Coffee", "Food", "expense", "#e0a26b", "☕", False),
    ("Transport", "Getting around", "expense", "#a78bfa", "🚆", False), ("Taxis", "Getting around", "expense", "#ffd27a", "🚕", False),
    ("Streaming", "Fun", "expense", "#f0abfc", "🎬", False), ("Going out", "Fun", "expense", "#c084fc", "🍷", False),
    ("Hobbies", "Fun", "expense", "#e879f9", "🎨", False),
    ("Gym", "Health", "expense", "#7df0a6", "🏋️", False), ("Pharmacy", "Health", "expense", "#34d399", "💊", False),
    ("Gifts", None, "expense", "#f472b6", "🎁", False), ("Bank fees", None, "expense", "#94a3b8", "🏦", False),
    ("Salary", "Money in & moves", "income", "#7df0a6", "💶", False),
    ("Transfers", "Money in & moves", "transfer", "#94a3b8", "🔄", False),
    ("Savings vault", "Money in & moves", "savings", "#5fc6e8", "🏦", False),
    ("Travel pot", "Money in & moves", "savings", "#f0abfc", "✈️", False),
]
# merchant description -> category (filed by hand in the older cycles, so the rules learn them)
FILED = {
    "Payment from Example Employer Ltd": "Salary", "Harbour Lettings": "Rent", "Power & Light Co": "Energy",
    "NetLine Fibre": "Internet & phone", "Corner Grocer": "Groceries", "FreshCo Market": "Groceries",
    "Green Basket": "Groceries", "Noodle Bar": "Eating out", "Pizza Uno": "Eating out", "Taco Lab": "Eating out",
    "Bean & Leaf Café": "Coffee", "Metro Transit monthly pass": "Transport", "RideNow": "Taxis",
    "StreamFlix": "Streaming", "TuneBox": "Streaming", "Riverside Cinema": "Going out", "Club Lumen": "Going out",
    "Paint Supply Co": "Hobbies", "FitWorks Gym": "Gym", "Parkside Pharmacy": "Pharmacy", "Gift Shop Lumi": "Gifts",
    "Premium plan fee": "Bank fees",
}
# budget per cycle in euros (expense categories only)
PLAN = {"Rent": 475, "Energy": 25, "Internet & phone": 40, "Groceries": 300, "Eating out": 120, "Coffee": 50,
        "Transport": 49, "Taxis": 50, "Streaming": 25, "Going out": 100, "Hobbies": 75, "Gym": 35, "Pharmacy": 15,
        "Gifts": 40, "Bank fees": 9}
ROLLOVER_PLAN = {"Groceries": 320, "Eating out": 130}
INCOME = 1980_00
NEW_MERCHANTS = [(2, "Kiosk 24", -4.50), (6, "Kiosk 24", -6.20), (10, "Kiosk 24", -3.80), (15, "Kiosk 24", -5.10),
                 (3, "Bookshop Lumen", -18.90), (13, "Bookshop Lumen", -24.00), (8, "Hardware Depot", -42.35),
                 (11, "Flea Market Stall", -12.00), (12, "Flea Market Stall", -8.00), (14, "Online Order 4471023", -29.99)]


def pick_payday(today: date, target_day: int = 19) -> int:
    """The cycle start day (1-28) that puts today closest to `target_day` of its cycle."""
    return min(range(1, 29), key=lambda sd: (abs(cycle_day(today, cycle_start(today, sd)) - target_day), sd))


class _Rows:
    def __init__(self, rnd: random.Random):
        self.rnd = rnd
        self.rows: list[dict] = []

    def add(self, d: date, desc: str, eur: float, *, kind: str | None = None, product: str = "Current", fee: float = 0.0,
            currency: str = "EUR", state: str = "COMPLETED", hour: int | None = None):
        h = hour if hour is not None else self.rnd.randint(8, 21)
        started = datetime(d.year, d.month, d.day, h, self.rnd.randint(0, 59), self.rnd.randint(0, 59))
        self.rows.append({"Type": kind or ("TOPUP" if eur > 0 else "CARD_PAYMENT"), "Product": product,
                          "started": started, "Description": desc, "amount": round(eur * 100), "fee": round(fee * 100),
                          "Currency": currency, "State": state})

    def to_csv(self, rows: list[dict]) -> str:
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow(HEAD)
        for r in rows:
            done = "" if r["State"] == "PENDING" else (r["started"] + timedelta(minutes=3)).strftime("%Y-%m-%d %H:%M:%S")
            bal = "" if r.get("balance") is None else f"{r['balance'] / 100:.2f}"
            w.writerow([r["Type"], r["Product"], r["started"].strftime("%Y-%m-%d %H:%M:%S"), done, r["Description"],
                        f"{r['amount'] / 100:.2f}", f"{r['fee'] / 100:.2f}", r["Currency"], r["State"], bal])
        return out.getvalue()


def _generate(first: date, until: date, current: date, payday: int, rnd: random.Random) -> list[dict]:
    rows = _Rows(rnd)
    add = rows.add
    between = lambda a, b: rnd.randint(a, b) / 100          # noqa: E731
    for n in range((until - first).days + 1):
        d = first + timedelta(days=n)
        dom, dow = d.day, d.weekday()                       # Monday = 0
        if dom == payday:
            add(d, "Payment from Example Employer Ltd", INCOME / 100, kind="TOPUP", hour=6)
            add(d, "Harbour Lettings", -950.00, kind="TRANSFER", hour=9)
            add(d, "Housemate payback", 520.00, kind="TRANSFER", hour=19)
        if dom == (payday % 28) + 1:
            add(d, "To pocket EUR Savings from EUR", -300.00, kind="TRANSFER", hour=7)
            add(d, "To pocket EUR Savings from EUR", 300.00, kind="TRANSFER", product="Savings", hour=7)
            add(d, "Metro Transit monthly pass", -49.00)
        if dom == ((payday + 1) % 28) + 1:
            add(d, "To pocket EUR Travel from EUR", -150.00, kind="TRANSFER", hour=20)
            add(d, "To pocket EUR Travel from EUR", 150.00, kind="TRANSFER", product="Travel", hour=20)
        if dom == 1:
            add(d, "FitWorks Gym", -35.00, hour=5)
        if dom == 2:
            add(d, "TuneBox", -10.99, hour=4)
        if dom == 9:
            add(d, "Premium plan fee", -8.99, kind="FEE", hour=3)
        if dom == 15:
            add(d, "Power & Light Co", -between(5500, 6700), hour=10)
        if dom == 16:
            add(d, "StreamFlix", -13.99, hour=4)
        if dom == 20:
            add(d, "NetLine Fibre", -39.99, hour=4)
        if dom == 28:
            add(d, "Interest earned", 0.0, kind="INTEREST", product="Savings", hour=2)     # amount set when balances run
        if dow == 5:                                         # the weekly shop, plus small top-ups
            add(d, rnd.choice(["FreshCo Market", "Green Basket"]), -between(5200, 7800), hour=11)
        elif rnd.random() < 0.18:
            add(d, "Corner Grocer", -between(600, 2400))
        if (dow == 4 and rnd.random() < 0.75) or rnd.random() < 0.10:
            add(d, rnd.choice(["Noodle Bar", "Pizza Uno", "Taco Lab"]), -between(1200, 3200), hour=rnd.randint(12, 21))
        if dow < 5 and rnd.random() < 0.45:
            add(d, "Bean & Leaf Café", -between(320, 610), hour=8)
        if rnd.random() < 0.07:
            add(d, "RideNow", -between(900, 2600))
        if dow == 5 and rnd.random() < 0.55:
            add(d, rnd.choice(["Riverside Cinema", "Club Lumen"]), -between(1500, 5500), hour=21)
        if rnd.random() < 0.05:
            add(d, "Paint Supply Co", -between(1200, 4800))
        if rnd.random() < 0.03:
            add(d, "Parkside Pharmacy", -between(500, 2200))
        if rnd.random() < 0.02:
            add(d, "Gift Shop Lumi", -between(1500, 6000))
    # the current cycle: new merchants that still need a category, a refund, a pending card payment,
    # a payment in another currency, and a reverted one (skipped on import)
    for offset, desc, eur in NEW_MERCHANTS:
        d = current + timedelta(days=offset)
        if d <= until:
            add(d, desc, eur)
    extras = [(4, "Corner Grocer", 7.49, "CARD_REFUND", "EUR", "COMPLETED"),
              (9, "Exchanged to USD", -40.00, "EXCHANGE", "EUR", "COMPLETED"),
              (9, "Exchanged to USD", 43.12, "EXCHANGE", "USD", "COMPLETED"),
              (10, "Diner on 5th", -27.40, "CARD_PAYMENT", "USD", "COMPLETED"),
              (5, "TuneBox", -10.99, "CARD_PAYMENT", "EUR", "REVERTED")]
    for offset, desc, eur, kind, cur, state in extras:
        d = current + timedelta(days=offset)
        if d <= until:
            add(d, desc, eur, kind=kind, currency=cur, state=state)
    if until >= current:
        add(until, "FreshCo Market", -31.20, state="PENDING", hour=18)

    out = sorted(rows.rows, key=lambda r: (r["started"], r["Product"]))
    balances = {"Current": 1250_00, "Savings": 1800_00, "Travel": 0}
    for r in out:
        if r["Currency"] != "EUR" or r["State"] in ("PENDING", "REVERTED"):
            continue
        if r["Type"] == "INTEREST":
            r["amount"] = round(balances["Savings"] * 0.0021)
        balances[r["Product"]] += r["amount"] - r["fee"]
        r["balance"] = balances[r["Product"]]
    return out


def _logo_png(size: int = 64) -> bytes:
    """A small play-button logo (PNG) for the Streaming category, drawn here so no image file ships."""
    bg, fg = (43, 18, 64), (240, 171, 252)
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            u, v = x / size, y / size
            inside = 0.36 <= u <= 0.72 and abs(v - 0.5) <= (0.72 - u) * 0.62
            raw += bytes(fg if inside else bg)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def _remove(path: Path) -> None:
    for p in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        if p.exists():
            p.unlink()


def create(path: Path | str, force: bool = False, payday: int | None = None, today: date | None = None) -> dict:
    path = Path(path)
    today = today or date.today()
    if path.exists() and not force:
        raise FileExistsError(f"{path} already exists. Use --force to replace it, or --db to pick another file.")
    if payday is not None and not 1 <= payday <= 28:
        raise ValueError("payday must be 1-28")
    payday = payday or pick_payday(today)
    _remove(path)
    old_env = os.environ.get("PAYCYCLE_DB")
    os.environ["PAYCYCLE_DB"] = str(path)                  # the importer backs up the database it is pointed at
    try:
        return _build(path, payday, today)
    finally:
        if old_env is None:
            os.environ.pop("PAYCYCLE_DB", None)
        else:
            os.environ["PAYCYCLE_DB"] = old_env


def _build(path: Path, payday: int, today: date) -> dict:
    rnd = random.Random(SEED)
    current = cycle_start(today, payday)
    first = current
    for _ in range(5):
        first = prev_cycle_start(first)
    until = today - timedelta(days=1)
    rows = _generate(first, until, current, payday, rnd)
    older = [r for r in rows if r["started"].date() < current]
    newer = [r for r in rows if r["started"].date() >= current]

    conn = db.connect(path)
    try:
        db.set_meta(conn, "cycle_start_day", str(payday))
        db.set_meta(conn, "default_income_cents", str(INCOME))
        gid = {name: catalog.create_group(conn, {"name": name, "colour": c, "icon": i})["id"] for name, c, i in GROUPS}
        cid = {}
        for name, group, kind, colour, icon, rollover in CATEGORIES:
            cid[name] = catalog.create_category(conn, {"name": name, "group_id": gid.get(group), "kind": kind,
                                                       "colour": colour, "icon": icon, "rollover": rollover})["id"]
        catalog.set_logo(conn, cid["Streaming"], _logo_png())

        # 1. the older cycles: import, then file each merchant once (the rules learn it)
        csv_old = _Rows(rnd).to_csv(older)
        importer.import_csv(conn, csv_old, f"account-statement_{first}_{current - timedelta(days=1)}.csv", "tab", today=today)
        for desc, cat in FILED.items():
            rules.file_merchant(conn, desc, cid[cat])
        rules.upsert_rule(conn, "starts_with", "to pocket eur savings", cid["Savings vault"], "user")
        rules.upsert_rule(conn, "starts_with", "to pocket eur travel", cid["Travel pot"], "user")
        rules.upsert_rule(conn, "starts_with", "exchanged to", cid["Transfers"], "user")
        rules.apply(conn)
        # the housemate pays back half the rent and part of the energy bill: one payment, two categories
        lines = [{"category_id": cid["Rent"], "amount_cents": 475_00, "note": "half the rent"},
                 {"category_id": cid["Groceries"], "amount_cents": 45_00, "note": "shared shopping"}]
        for (tid,) in conn.execute("SELECT id FROM transactions WHERE description = 'Housemate payback'").fetchall():
            rules.set_split(conn, tid, lines, remember=True)
        ride = conn.execute("SELECT id FROM transactions WHERE description = 'RideNow' ORDER BY date DESC LIMIT 1").fetchone()
        if ride:
            conn.execute("UPDATE transactions SET note = 'Airport, shared with a friend' WHERE id = ?", (ride[0],))

        # 2. budgets: one plan from the first cycle (it carries forward to later cycles); the two rollover
        #    categories get their first budget two cycles ago, so their carry-over starts there
        catalog.set_plan(conn, first, [{"category_id": cid[k], "amount_cents": v * 100} for k, v in PLAN.items()
                                       if k not in ROLLOVER_PLAN], income_cents=INCOME)
        tweak = prev_cycle_start(prev_cycle_start(current))
        catalog.set_plan(conn, tweak, [{"category_id": cid[k], "amount_cents": v * 100} for k, v in ROLLOVER_PLAN.items()])

        # 3. the current cycle as a second statement: rules and the split template file it
        if newer:
            importer.import_csv(conn, _Rows(rnd).to_csv(newer), f"account-statement_{current}_{until}.csv", "tab", today=today)

        # 4. recurring: confirm the bills the detector found, leave the transit pass as a suggestion
        recurring.detect(conn, today)
        for key in ("streamflix", "tunebox", "fitworks gym", "power light co", "netline fibre", "harbour lettings"):
            if conn.execute("SELECT 1 FROM recurring WHERE merchant_key = ?", (key,)).fetchone():
                recurring.update(conn, key, {"status": "confirmed"})
        # pocket moves were spotted before the rules filed them as savings; dismiss them as a user would
        for (key,) in conn.execute("SELECT merchant_key FROM recurring WHERE merchant_key LIKE 'to pocket %'").fetchall():
            recurring.update(conn, key, {"status": "dismissed"})

        # 5. goals: one follows the savings pocket's balance, one adds up a savings category, one is by hand
        goals.create_goal(conn, {"name": "Rainy-day fund", "target_cents": 6000_00, "product": "Savings",
                                 "target_date": (today + timedelta(days=300)).isoformat(), "icon": "🎯",
                                 "colour": "#5fc6e8"}, today=today)
        goals.create_goal(conn, {"name": "Trip to Lisbon", "target_cents": 1500_00, "category_id": cid["Travel pot"],
                                 "target_date": (today + timedelta(days=120)).isoformat(), "icon": "✈️",
                                 "colour": "#f0abfc"}, today=today)
        goals.create_goal(conn, {"name": "New laptop", "target_cents": 1400_00, "start_cents": 350_00, "icon": "💻",
                                 "colour": "#a78bfa"}, today=today)

        n_tx = conn.execute("SELECT count(*) FROM transactions").fetchone()[0]
        n_review = conn.execute("SELECT count(DISTINCT merchant_key) FROM ledger WHERE category_id IS NULL AND currency = 'EUR' "
                                "AND product = 'Current'").fetchone()[0]
        return {"transactions": n_tx, "cycles": 6 if newer else 5, "payday": payday, "to_review": n_review,
                "first": first.isoformat(), "until": until.isoformat()}
    finally:
        conn.close()
