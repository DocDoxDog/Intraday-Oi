"""Silent-failure detectors: stuck feeds and bad ticks."""
from __future__ import annotations

import json
import math
from statistics import median
from typing import Any


def is_frozen(samples: list[Any], *, repeats: int = 4) -> bool:
    """True when the last *repeats* payloads are identical. Skip closed markets."""
    if repeats < 2 or len(samples) < repeats:
        return False
    keys = {json.dumps(s, sort_keys=True, default=str) for s in samples[-repeats:]}
    return len(keys) == 1


def mad_outliers(values: list[float], *, k: float = 6.0, window: int = 48) -> list[int]:
    """Indexes far from the trailing median. Trailing only, so no look-ahead."""
    flagged: list[int] = []
    for i, value in enumerate(values):
        past = [v for v in values[max(0, i - window):i] if math.isfinite(v)]
        if not math.isfinite(value):
            flagged.append(i)
            continue
        if len(past) < 12:
            continue
        centre = median(past)
        mad = median(abs(v - centre) for v in past)
        if mad > 0 and abs(value - centre) > k * 1.4826 * mad:
            flagged.append(i)
    return flagged


def inspect_ohlcv(ohlcv: Any, *, recent: int = 3) -> dict[str, Any]:
    """Report stuck feeds and suspect closes per timeframe. Observes only."""
    report: dict[str, Any] = {}
    for timeframe, rows in (ohlcv or {}).items() if isinstance(ohlcv, dict) else []:
        if not isinstance(rows, list):
            continue
        bars = [r for r in rows if isinstance(r, dict)]
        closes: list[float] = []
        for bar in bars:
            try:
                closes.append(float(bar["close"]))
            except (KeyError, TypeError, ValueError):
                closes.append(math.nan)
        prices = [[b.get(k) for k in ("open", "high", "low", "close")] for b in bars]
        frozen = is_frozen(prices)
        suspects = [i for i in mad_outliers(closes) if i >= len(closes) - recent]
        if frozen or suspects:
            report[str(timeframe)] = {
                "frozen": frozen,
                "suspect_closes": [closes[i] if math.isfinite(closes[i]) else None for i in suspects],
            }
    return report
