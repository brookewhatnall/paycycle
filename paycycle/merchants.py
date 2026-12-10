import re
import unicodedata


def merchant_key(description: str) -> str:
    """Stable key for 'the same vendor': case-folded, long numbers (refs, terminal ids) collapsed to '#'."""
    s = unicodedata.normalize("NFKC", description or "").casefold()
    s = re.sub(r"\d{3,}", "#", s)
    s = re.sub(r"[^\w#]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()
