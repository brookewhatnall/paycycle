import pytest
from paycycle.revolut import parse, RevolutFormatError
from conftest import FIXTURES

TEXT = (FIXTURES / "revolut_sample.csv").read_text()


def test_parses_and_skips_reverted():
    res = parse(TEXT)
    assert res.total == 9 and len(res.rows) == 8 and res.skipped == 1
    quickbite = [r for r in res.rows if r.description == "QuickBite"]
    assert len(quickbite) == 2 and quickbite[0].id != quickbite[1].id          # identical rows stay distinct
    assert quickbite[0].amount_cents == -2350 and quickbite[0].date == "2026-11-11"


def test_fee_and_pending():
    res = parse(TEXT)
    ex = next(r for r in res.rows if r.type == "EXCHANGE")
    assert ex.fee_cents == 25 and ex.currency == "EUR"
    grocer = next(r for r in res.rows if r.description == "Corner Grocer")
    assert grocer.state == "PENDING" and grocer.completed_at is None and grocer.balance_cents is None


def test_ids_are_stable_across_state_change():
    a = parse(TEXT).rows
    b = parse(TEXT.replace(",,Corner Grocer,-41.20,0.00,EUR,PENDING,", ",2026-11-13 08:00:00,Corner Grocer,-41.20,0.00,EUR,COMPLETED,1820.00")).rows
    assert {r.id for r in a} == {r.id for r in b}


def test_bom_and_wrong_file():
    assert len(parse("\ufeff" + TEXT).rows) == 8
    with pytest.raises(RevolutFormatError, match="Started Date"):
        parse("Date,Amount\n2026-01-01,5\n")
