from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

import pytest

from src import elliott_counter as ec
from src import technique_engine as te


def _piv(prices, first="L"):
    out, t = [], first
    for i, p in enumerate(prices):
        out.append({"index": i * 5, "price": p, "type": t})
        t = "H" if t == "L" else "L"
    return out


@pytest.mark.parametrize("prices,first,pattern", [
    ([100, 110, 105, 125, 118, 130], "L", "impulse"),
    ([100, 110, 105, 125, 118], "L", "impulse"),
    ([100, 112, 104, 113, 106.5, 114], "L", "ending diagonal"),
    ([100, 110, 104, 118], "L", "zigzag"),
    ([100, 110, 100.5, 109.5], "L", "regular flat"),
    ([100, 110, 98, 113], "L", "expanded flat"),
    ([100, 110, 99, 107], "L", "running flat"),
    ([100, 120, 105, 116, 108, 113], "L", "contracting triangle"),
    ([200, 180, 195, 184, 192, 187], "H", "contracting triangle"),
    ([100, 110, 104, 114, 106, 112, 108, 118], "L", "double three"),
])
def test_elliott_counter_recognises_each_structure(prices, first, pattern):
    best = ec.best_count([_piv(prices, first)])
    assert best and best["pattern"] == pattern


def test_impulse_rules_reject_overlap_and_short_wave3():
    # wave 4 overlaps wave 1 and legs do not contract -> not an impulse
    assert ec._impulse(_piv([100, 110, 105, 125, 108, 130]), 1, 6) is None
    # wave 3 shortest
    assert ec._impulse(_piv([100, 120, 110, 118, 112, 140]), 1, 6) is None


def _synthetic_rows(n=160):
    t0 = datetime(2026, 11, 6, 0, 0, tzinfo=timezone.utc)
    rows, price = [], 4000.0
    for i in range(n):
        price += math.sin(i / 7.0) * 4 + (0.5 if i % 11 else -3)
        o = price
        c = price + math.sin(i / 3.0) * 2
        rows.append({"open": o, "high": max(o, c) + 1.5, "low": min(o, c) - 1.5, "close": c,
                     "datetime": (t0 + timedelta(minutes=15 * i)).isoformat()})
    return rows


def test_analyze_returns_all_ten_techniques():
    rows = _synthetic_rows()
    out = te.analyze(rows, "m15", rows[-1]["close"], {})
    assert out["status"] == "OK"
    assert set(out["techniques"]) == set(te.TECHNIQUES)
    for res in out["techniques"].values():
        assert {"status", "headline", "detail"} <= set(res)


def test_tdt_counts_candles_from_last_swing():
    rows = _synthetic_rows()
    res = te.analyze(rows, "m15", rows[-1]["close"], {})["techniques"]["TDT"]
    assert res["count"] >= 1 and res["marks"][0]["count"] == 1
    assert res["phase"] in {"early", "retrace window", "late", "reversal confirm", "exhaustion"}


def test_analyze_needs_enough_rows():
    assert te.analyze(_synthetic_rows(20), "m15", 4000.0, {})["status"] == "INSUFFICIENT_DATA"
