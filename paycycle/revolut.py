"""Revolut statement CSV -> normalised rows. Pure: no DB."""
import csv
import hashlib
import io
from collections import Counter
from dataclasses import dataclass

from .merchants import merchant_key
from .money import to_cents

REQUIRED = ["Type", "Product", "Started Date", "Completed Date", "Description", "Amount", "Fee", "Currency", "State"]
SKIP_STATES = {"REVERTED", "DECLINED", "FAILED"}


class RevolutFormatError(ValueError):
    pass


@dataclass(frozen=True)
class Row:
    id: str
    product: str
    type: str
    started_at: str
    completed_at: str | None
    date: str
    description: str
    merchant_key: str
    amount_cents: int
    fee_cents: int
    currency: str
    state: str
    balance_cents: int | None
    line: int


@dataclass
class ParseResult:
    rows: list[Row]
    total: int
    skipped: int


def parse(text: str) -> ParseResult:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
    if missing:
        raise RevolutFormatError("This isn't a Revolut statement CSV (missing: " + ", ".join(missing) + ").")
    seen: Counter[str] = Counter()
    rows, total, skipped = [], 0, 0
    for line, r in enumerate(reader, start=2):
        total += 1
        state = (r["State"] or "").strip().upper()
        if state in SKIP_STATES:
            skipped += 1
            continue
        started = (r["Started Date"] or "").strip()
        if len(started) < 10:
            raise RevolutFormatError(f"Line {line}: no Started Date.")
        product = (r["Product"] or "").strip() or "Current"
        desc = (r["Description"] or "").strip()
        try:
            amount = to_cents(r["Amount"])
            fee = to_cents(r["Fee"])
            bal = (r.get("Balance") or "").strip()
            balance = to_cents(bal) if bal else None
        except ValueError as e:
            raise RevolutFormatError(f"Line {line}: {e}.") from None
        currency = (r["Currency"] or "").strip().upper()
        base = "|".join((product, started, desc, str(amount), currency))
        seen[base] += 1
        tid = "rv_" + hashlib.sha1(f"{base}|{seen[base]}".encode()).hexdigest()[:24]
        rows.append(Row(
            id=tid, product=product, type=(r["Type"] or "").strip(), started_at=started,
            completed_at=(r["Completed Date"] or "").strip() or None, date=started[:10],
            description=desc, merchant_key=merchant_key(desc), amount_cents=amount,
            fee_cents=fee, currency=currency, state=state or "COMPLETED",
            balance_cents=balance, line=line))
    return ParseResult(rows, total, skipped)
