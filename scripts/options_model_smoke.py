"""CI smoke test for the options model benchmark.

This is deliberately synthetic. It validates the research plumbing only and
must never be interpreted as trading performance.
"""
from __future__ import annotations

import json
import random

from src.options_model_benchmark import evaluate_models


def build_fixture(n: int = 420) -> list[dict]:
    rng = random.Random(123)
    rows = []
    for i in range(n):
        momentum = rng.uniform(-0.01, 0.01)
        gamma = 1 if i % 3 else -1
        future = 0.0035 * momentum * 100 + 0.0012 * gamma + rng.gauss(0, 0.002)
        rows.append({
            "captured_at": f"2026-01-01T00:{i % 60:02d}:00+00:00",
            "cfd_price": 3800.0,
            "future_chg": momentum,
            "basis_diff": 2.0,
            "vol": 25.0,
            "dte": 3.0,
            "future_return_60m": future,
            "market_state": {
                "gamma": {"net_gex": 1_000_000.0 * gamma, "put_wall": 3780, "call_wall": 3820},
                "volatility": {"iv": 25.0, "iv_change_1h": momentum * 100},
                "flow": {
                    "oi_change_put": 100 * (1 + gamma),
                    "oi_change_call": 100 * (1 - gamma),
                },
                "levels": {"support_current": 3780, "resistance_current": 3820},
                "history": {"1h": {"price": momentum * 10}},
            },
        })
    return rows


if __name__ == "__main__":
    report = evaluate_models(
        build_fixture(),
        target="future_return_60m",
        threshold=0.0005,
        train_size=220,
        validation_size=50,
        test_size=50,
        step_size=50,
        embargo=12,
        seeds=(7, 19, 42),
    )
    assert report["status"] == "OK"
    assert report["best_oos_model"]
    print(json.dumps({
        "status": "SMOKE_ONLY_NO_MARKET_VALIDATION",
        "best_model": report["best_oos_model"],
        "models": list(report["models"]),
    }, ensure_ascii=False, indent=2))
