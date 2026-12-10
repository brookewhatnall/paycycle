"""Money as integer cents. Never floats."""
from decimal import Decimal, InvalidOperation


def to_cents(text: str) -> int:
    s = (text or "").strip().replace(",", "")
    if not s:
        return 0
    try:
        return int((Decimal(s) * 100).quantize(Decimal("1")))
    except InvalidOperation:
        raise ValueError(f"not an amount: {text!r}") from None


def fmt_eur(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    c = abs(cents)
    whole, frac = divmod(c, 100)
    body = f"{whole:,}" if frac == 0 else f"{whole:,}.{frac:02d}"
    return f"{sign}€{body}"
