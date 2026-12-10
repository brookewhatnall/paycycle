from datetime import date
import pytest
from paycycle import recurring
from paycycle.merchants import merchant_key


def _add(conn, desc, day, cents):
    conn.execute("INSERT INTO transactions(id, product, started_at, date, description, merchant_key, amount_cents, currency, state, created_at)"
                 " VALUES (?, 'Current', ?, ?, ?, ?, ?, 'EUR', 'COMPLETED', 'x')",
                 (f"{desc}{day}", day + " 10:00:00", day, desc, merchant_key(desc), cents))


def test_monthly_subscription_detected_with_next_due(conn):
    for d in ("2026-08-16", "2026-09-16", "2026-10-16", "2026-11-16"):
        _add(conn, "StreamFlix.com", d, -1399)
    assert recurring.detect(conn, date(2026, 12, 1)) == 1
    r = conn.execute("SELECT * FROM recurring").fetchone()
    assert (r["kind"], r["status"], r["cadence_days"], r["typical_cents"], r["next_due"]) == ("subscription", "detected", 30, 1399, "2026-12-16")


def test_irregular_and_wildly_varying_are_ignored(conn):
    for d, c in (("2026-09-01", -500), ("2026-09-03", -9000), ("2026-10-20", -1200), ("2026-11-02", -300)):
        _add(conn, "Corner Grocer", d, c)
    assert recurring.detect(conn, date(2026, 12, 1)) == 0


def test_dismissed_stays_dismissed(conn):
    for d in ("2026-08-16", "2026-09-16", "2026-10-16"):
        _add(conn, "Gym", d, -4500)
    recurring.detect(conn, date(2026, 11, 1))
    recurring.update(conn, "gym", {"status": "dismissed"})
    _add(conn, "Gym", "2026-11-16", -4500)
    recurring.detect(conn, date(2026, 12, 1))
    assert conn.execute("SELECT status, kind FROM recurring").fetchone()[:] == ("dismissed", "bill")


def test_stopped_subscription_not_suggested(conn):
    for d in ("2026-03-01", "2026-04-01", "2026-05-01"):
        _add(conn, "Old App", d, -999)
    assert recurring.detect(conn, date(2026, 12, 1)) == 0


# --- edge cases ----------------------------------------------------------------------------------

def test_track_by_hand_and_update_validation(conn):
    _add(conn, "Gym", "2026-11-16", -4500)
    r = recurring.track(conn, "Gym2026-11-16", 30, "bill")
    assert (r["status"], r["kind"], r["next_due"], r["typical_cents"]) == ("confirmed", "bill", "2026-12-16", 4500)
    with pytest.raises(ValueError):
        recurring.track(conn, "Gym2026-11-16", 12, "bill")
    with pytest.raises(ValueError):
        recurring.update(conn, "gym", {"kind": "weird"})
    with pytest.raises(LookupError):
        recurring.update(conn, "nope", {"status": "confirmed"})
    assert recurring.update(conn, "gym", {"label": "  Fitness  "})["label"] == "Fitness"


def test_list_split(conn):
    for d in ("2026-08-16", "2026-09-16", "2026-10-16", "2026-11-16"):
        _add(conn, "StreamFlix.com", d, -1399)
        _add(conn, "Gym", d, -4500)
    recurring.detect(conn, date(2026, 12, 1))
    recurring.update(conn, "gym", {"status": "dismissed"})
    out = recurring.list_all(conn)
    assert [r["merchant_key"] for r in out["rows"]] == ["streamflix com"]
    assert [r["merchant_key"] for r in out["dismissed"]] == ["gym"]
    assert out["rows"][0]["varies"] is False
