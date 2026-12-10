import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))      # so test modules can `from conftest import FIXTURES`

from paycycle import db  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    path = tmp_path / "budget.db"
    monkeypatch.setenv("PAYCYCLE_DB", str(path))
    c = db.connect(path)
    yield c
    c.close()
