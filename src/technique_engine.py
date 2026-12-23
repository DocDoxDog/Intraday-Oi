"""Multi-technique price-action engine for the SMC / technique chart.

Pure functions over OHLC candles. Every technique returns the same shape::

    {"status": BULLISH|BEARISH|NEUTRAL|NONE, "headline": str, "detail": str,
     "items": [...]}

so the renderer can show one board chip per technique and draw only the few
items that matter. Nothing here looks ahead: pivots are emitted at their
confirmation candle and every break needs a candle *close*.

Techniques: SMC, ICT, CRT, Elliott (candidate), Wyckoff, MSNR, TDT (top-down
trend alignment), AMDX (Asia range -> London manipulation -> distribution ->
extension), Turtle Soup and Liquidity. Elliott and Wyckoff are heuristic and are
labelled as candidates; they never claim certainty.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any

from src.smc_structure_engine import (
    _atr,
    _confirmed_pivots,
    _fvg_zones,
    _liquidity_pools,
    _order_blocks,
    _structure_events,
)

TECHNIQUES = (
    "SMC", "ICT", "CRT", "ELLIOTT", "WYCKOFF",
    "MSNR", "TDT", "AMDX", "TURTLE", "LIQUIDITY",
)
BULL, BEAR, NEUTRAL, NONE = "BULLISH", "BEARISH", "NEUTRAL", "NONE"

try:  # New York clock drives every ICT/CME session boundary.
    from zoneinfo import ZoneInfo

    _ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - fixed-offset fallback
    _ET = timezone(timedelta(hours=-5))


def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def _utc(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _et(value: Any) -> datetime | None:
    dt = _utc(value)
    return dt.astimezone(_ET) if dt else None


def _fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:,.1f}"


def _empty(headline: str = "no signal", detail: str = "") -> dict[str, Any]:
    return {"status": NONE, "headline": headline, "detail": detail, "items": []}


# --------------------------------------------------------------------- SMC
def _smc(rows, atr, current, highs, lows):
    events, bias = _structure_events(rows, highs, lows, atr)
    fvg = _fvg_zones(rows, atr, current)
    obs = _order_blocks(rows, events, current)
    lookback = rows[-150:]
    rh, rl = max(r["high"] for r in lookback), min(r["low"] for r in lookback)
    eq = (rh + rl) / 2.0
    location = "PREMIUM" if current > eq else "DISCOUNT"
    last = events[-1] if events else None
    status = bias if bias in (BULL, BEAR) else NEUTRAL
    head = (
        f"{'BULL' if bias == BULL else 'BEAR'} {last['type']} · {location[:4]}"
        if last else f"no break · {location[:4]}"
    )
    return {
        "status": status,
        "headline": head,
        "detail": f"structure {bias.lower()}, price in {location.lower()} of the dealing range",
        "items": [],
        "events": events[-3:],
        "order_blocks": obs,
        "fvg": fvg,
        "dealing_range": {"high": rh, "low": rl, "eq": eq, "location": location},
    }


# --------------------------------------------------------------------- ICT
_KILLZONES = (
    ("ASIA", 20 * 60, 24 * 60),
    ("LONDON", 2 * 60, 5 * 60),
    ("NY AM", 7 * 60, 10 * 60),
    ("NY PM", 13 * 60 + 30, 16 * 60),
)


def _killzone_of(dt_et: datetime | None) -> str | None:
    if dt_et is None:
        return None
    minute = dt_et.hour * 60 + dt_et.minute
    for name, start, end in _KILLZONES:
        if start <= minute < end:
            return name
    return None


def _fx_day(dt_et: datetime) -> Any:
    """Trading day id: the FX day rolls at 18:00 New York."""
    return (dt_et - timedelta(hours=18)).date()


def _ict(rows, atr, current, highs, lows, bias):
    bands: list[dict[str, Any]] = []
    run: dict[str, Any] | None = None
    for i, row in enumerate(rows):
        name = _killzone_of(_et(row.get("datetime")))
        if name and run and run["name"] == name and i == run["i1"] + 1:
            run["i1"] = i
        else:
            if run:
                bands.append(run)
            run = {"name": name, "i0": i, "i1": i} if name else None
    if run:
        bands.append(run)

    last_et = _et(rows[-1].get("datetime"))
    now_kz = _killzone_of(last_et)

    # Previous-day high/low (FX day).
    by_day: dict[Any, list[dict[str, Any]]] = {}
    for row in rows:
        dt = _et(row.get("datetime"))
        if dt:
            by_day.setdefault(_fx_day(dt), []).append(row)
    days = sorted(by_day)
    pdh = pdl = None
    if len(days) >= 2:
        prev = by_day[days[-2]]
        pdh, pdl = max(r["high"] for r in prev), min(r["low"] for r in prev)

    # OTE (0.62-0.79) of the latest confirmed external leg, in the bias direction.
    ote = None
    if highs and lows:
        last_high, last_low = highs[-1], lows[-1]
        if last_high["index"] > last_low["index"]:  # up-leg low -> high
            leg = last_high["price"] - last_low["price"]
            if leg > atr * 1.5:
                ote = {"side": BULL, "from": last_low["index"], "to": last_high["index"],
                       "low": last_high["price"] - 0.79 * leg, "high": last_high["price"] - 0.62 * leg}
        else:
            leg = last_high["price"] - last_low["price"]
            if leg > atr * 1.5:
                ote = {"side": BEAR, "from": last_high["index"], "to": last_low["index"],
                       "low": last_low["price"] + 0.62 * leg, "high": last_low["price"] + 0.79 * leg}
    in_ote = bool(ote and ote["low"] <= current <= ote["high"])
    kz_text = f"in {now_kz} KZ" if now_kz else "off kill-zone"
    head = f"{kz_text}" + (" · in OTE" if in_ote else "")
    status = ote["side"] if (in_ote and ote) else (bias if now_kz and bias in (BULL, BEAR) else NEUTRAL)
    return {
        "status": status, "headline": head,
        "detail": "ICT kill-zones (New York time), previous-day range and OTE of the last leg",
        "items": [], "killzones": bands, "pdh": pdh, "pdl": pdl, "ote": ote, "now_kz": now_kz,
    }


# --------------------------------------------------------------------- CRT
def _htf_groups(rows, timeframe):
    """Group candles into the HTF candle used for CRT (H1 for M15, H4 for H1)."""
    groups: list[dict[str, Any]] = []
    key_prev = None
    for i, row in enumerate(rows):
        dt = _et(row.get("datetime"))
        if dt is None:
            continue
        if timeframe == "h1":
            key = (_fx_day(dt), ((dt.hour - 18) % 24) // 4)
        else:
            key = (dt.date(), dt.hour)
        if key != key_prev:
            groups.append({"i0": i, "i1": i, "open": row["open"], "high": row["high"],
                           "low": row["low"], "close": row["close"]})
            key_prev = key
        else:
            g = groups[-1]
            g["i1"] = i
            g["high"] = max(g["high"], row["high"])
            g["low"] = min(g["low"], row["low"])
            g["close"] = row["close"]
    return groups


def _crt(rows, atr, current, timeframe):
    groups = _htf_groups(rows, timeframe)
    tf_name = "H4" if timeframe == "h1" else "H1"
    if len(groups) < 3:
        return _empty("need HTF candles")
    # Last group is still forming; allow it as a live C2.
    for k in range(len(groups) - 1, 1, -1):
        c2, c1 = groups[k], groups[k - 1]
        forming = k == len(groups) - 1
        bear = c2["high"] > c1["high"] and c2["close"] < c1["high"] and c2["close"] > c1["low"]
        bull = c2["low"] < c1["low"] and c2["close"] > c1["low"] and c2["close"] < c1["high"]
        if not (bear or bull) or (bear and bull):
            continue                                    # no sweep, or both sides swept = noise
        c1_range = c1["high"] - c1["low"]
        if c1_range < 1.0 * atr or c1_range > 14 * atr:
            continue                                    # C1 too small / too large for a usable CRT
        side = BEAR if bear else BULL
        target = c1["low"] if side == BEAR else c1["high"]
        stop = c2["high"] if side == BEAR else c2["low"]
        reached = (current <= target) if side == BEAR else (current >= target)
        failed = (current > stop) if side == BEAR else (current < stop)
        state = "REACHED" if reached else "FAILED" if failed else ("FORMING" if forming else "PENDING")
        eq = (c1["high"] + c1["low"]) / 2.0
        return {
            "status": side if state in {"PENDING", "FORMING"} else NEUTRAL,
            "headline": f"{tf_name} {'high' if side == BEAR else 'low'} sweep → {_fmt(target)}",
            "detail": f"{state}: C2 swept C1 and closed back inside; TP1 = C1 50% ({_fmt(eq)}), TP2 = opposite side of C1; invalid beyond C2 extreme ({_fmt(stop)})",
            "items": [], "c1": c1, "c2": c2, "side": side, "target": target, "stop": stop,
            "eq": eq, "state": state, "tf": tf_name,
        }
    return _empty(f"no {tf_name} sweep", "no recent HTF candle swept the prior range and closed back inside")


# ----------------------------------------------------------------- ELLIOTT
def _zigzag(rows, threshold):
    pivots: list[dict[str, Any]] = []
    if not rows:
        return pivots
    direction = 0
    ext_i, ext_p = 0, rows[0]["close"]
    start_hi, start_lo = rows[0]["high"], rows[0]["low"]
    hi_i = lo_i = 0
    for i, row in enumerate(rows):
        if row["high"] > start_hi:
            start_hi, hi_i = row["high"], i
        if row["low"] < start_lo:
            start_lo, lo_i = row["low"], i
        if direction == 0:
            if start_hi - row["low"] >= threshold and hi_i < i:
                pivots.append({"index": hi_i, "price": start_hi, "type": "H"})
                direction, ext_i, ext_p = -1, i, row["low"]
            elif row["high"] - start_lo >= threshold and lo_i < i:
                pivots.append({"index": lo_i, "price": start_lo, "type": "L"})
                direction, ext_i, ext_p = 1, i, row["high"]
            continue
        if direction == 1:
            if row["high"] > ext_p:
                ext_i, ext_p = i, row["high"]
            elif ext_p - row["low"] >= threshold:
                pivots.append({"index": ext_i, "price": ext_p, "type": "H"})
                direction, ext_i, ext_p = -1, i, row["low"]
        else:
            if row["low"] < ext_p:
                ext_i, ext_p = i, row["low"]
            elif row["high"] - ext_p >= threshold:
                pivots.append({"index": ext_i, "price": ext_p, "type": "L"})
                direction, ext_i, ext_p = 1, i, row["high"]
    if direction != 0:
        pivots.append({"index": ext_i, "price": ext_p, "type": "H" if direction == 1 else "L", "provisional": True})
    return pivots


def _impulse_ok(p, up):
    s = 1 if up else -1
    w1, w3 = (p[1]["price"] - p[0]["price"]) * s, (p[3]["price"] - p[2]["price"]) * s
    if w1 <= 0 or w3 <= 0:
        return False
    if (p[2]["price"] - p[0]["price"]) * s <= 0:        # wave 2 never retraces past the start
        return False
    if (p[3]["price"] - p[1]["price"]) * s <= 0:        # wave 3 exceeds wave 1
        return False
    if len(p) >= 5:
        if (p[4]["price"] - p[1]["price"]) * s <= 0:    # wave 4 does not overlap wave 1
            return False
    if len(p) >= 6:
        w5 = (p[5]["price"] - p[4]["price"]) * s
        if w5 <= 0 or w3 < min(w1, w5):                 # wave 3 is never the shortest
            return False
    return True


def _elliott(rows, atr, current):
    from src import elliott_counter as ec

    coarse = _zigzag(rows, max(atr * 2.2, current * 0.0015))
    fine = _zigzag(rows, max(atr * 1.3, current * 0.0008))
    best = ec.best_count([coarse, fine])
    if not best:
        return _empty("no valid count", "no pivot sequence satisfies any impulse / diagonal / corrective rule set")
    alt = best.get("alternates") or []
    detail = best["detail"] + f" · confidence {best['confidence']}"
    if alt:
        detail += " · alt: " + "; ".join(a["pattern"] for a in alt)
    detail += " (heuristic candidate, not a forecast)"
    return {"status": best["status"], "headline": best["headline"], "detail": detail, "items": [],
            "pivots": best["pivots"], "labels": best["labels"], "target": best["target"],
            "side": best["side"], "pattern": best["pattern"], "family": best["family"],
            "confidence": best["confidence"], "invalidation": best["invalidation"],
            "lines": best["lines"], "alternates": alt}


# ----------------------------------------------------------------- WYCKOFF
def _wyckoff(rows, atr, current):
    n = len(rows)
    best = None
    for window in (60, 50, 40, 30):
        if n < window + 20:
            continue
        seg = rows[n - window:]
        hi, lo = max(r["high"] for r in seg), min(r["low"] for r in seg)
        rng = hi - lo
        if rng > atr * 7.5 or rng <= 0:
            continue
        top = sum(1 for r in seg if r["high"] >= hi - 0.2 * rng)
        bot = sum(1 for r in seg if r["low"] <= lo + 0.2 * rng)
        if top >= 2 and bot >= 2:
            best = (window, hi, lo)
            break
    if not best:
        return _empty("no range", "no compression range with two tests of each side")
    window, hi, lo = best
    i0 = n - window
    prior_close = rows[max(0, i0 - 40)]["close"]
    bias = "ACCUM" if rows[i0]["close"] < prior_close - atr else "DIST" if rows[i0]["close"] > prior_close + atr else "RANGE"
    events: list[dict[str, Any]] = []
    for i in range(i0, n):
        r = rows[i]
        if r["low"] < lo - 0.1 * atr and r["close"] > lo:
            events.append({"type": "SPRING", "index": i, "price": r["low"], "side": BULL})
        if r["high"] > hi + 0.1 * atr and r["close"] < hi:
            events.append({"type": "UTAD", "index": i, "price": r["high"], "side": BEAR})
    last = rows[-1]
    body = abs(last["close"] - last["open"])
    if last["close"] > hi + 0.2 * atr and body >= atr:
        events.append({"type": "SOS", "index": n - 1, "price": last["close"], "side": BULL})
    if last["close"] < lo - 0.2 * atr and body >= atr:
        events.append({"type": "SOW", "index": n - 1, "price": last["close"], "side": BEAR})
    last_ev = events[-1] if events else None
    status = last_ev["side"] if last_ev else NEUTRAL
    mid = (hi + lo) / 2.0
    if last_ev and last_ev["type"] in {"SOS", "SOW"}:
        phase = "D/E"
    elif last_ev and last_ev["type"] in {"SPRING", "UTAD"}:
        phase = "C"
    elif window < 15:
        phase = "A"
    elif (bias == "ACCUM" and last["close"] > mid) or (bias == "DIST" and last["close"] < mid):
        phase = "B/D"
    else:
        phase = "B"
    width = hi - lo
    cause = hi + width if bias != "DIST" else lo - width
    head = f"{bias} · ph {phase}" + (f" · {last_ev['type']}" if last_ev else "")
    return {
        "status": status, "headline": head,
        "detail": f"phase {phase} (A stop · B build · C Spring/UTAD · D trend in range · E exit); range-width cause projects to ~{_fmt(cause)} on breakout; Spring/UTAD = sweep + close back inside (heuristic, tick volume not used)",
        "items": [], "range": {"i0": i0, "i1": n - 1, "high": hi, "low": lo, "bias": bias}, "events": events[-3:],
    }


# ------------------------------------------------------------------- MSNR
def _msnr(rows, atr, current):
    """Malaysian SNR: A/V levels from the closing-price line; keep only fresh ones."""
    closes = [{"high": r["close"], "low": r["close"], "index": i} for i, r in enumerate(rows)]
    left = right = 3
    levels: list[dict[str, Any]] = []
    for i in range(left, len(rows) - right):
        c = rows[i]["close"]
        around = [rows[j]["close"] for j in range(i - left, i + right + 1) if j != i]
        if c > max(around):
            kind = "A"
        elif c < min(around):
            kind = "V"
        else:
            continue
        after = rows[i + right + 1:]
        # Fresh = no wick has revisited the level since it formed.
        touched = any(r["high"] >= c for r in after) if kind == "A" else any(r["low"] <= c for r in after)
        if not touched:
            levels.append({"kind": kind, "price": c, "index": i, "fresh": True})
    above = sorted([x for x in levels if x["price"] > current], key=lambda x: x["price"] - current)[:2]
    below = sorted([x for x in levels if x["price"] < current], key=lambda x: current - x["price"])[:2]
    chosen = above + below
    if not chosen:
        return _empty("no fresh A/V", "every recent close-line level has already been retested")
    near = min(chosen, key=lambda x: abs(x["price"] - current))
    return {
        "status": NEUTRAL, "headline": f"{near['kind']} {_fmt(near['price'])} fresh",
        "detail": "A = close-line peak (resistance), V = close-line trough (support); only untouched levels are kept",
        "items": chosen, "levels": chosen,
    }


# --------------------------------------------------------------------- TDT
def _ema(values, period):
    k = 2.0 / (period + 1)
    out, prev = [], None
    for v in values:
        prev = v if prev is None else v * k + prev * (1 - k)
        out.append(prev)
    return out


def _tf_bias(rows):
    if len(rows) < 30:
        return None
    highs, lows = _confirmed_pivots(rows, 3, 2)
    atr = _atr(rows) or 1.0
    _, bias = _structure_events(rows, highs, lows, atr)
    if bias in (BULL, BEAR):
        return bias
    closes = [r["close"] for r in rows]
    fast, slow = _ema(closes, 20)[-1], _ema(closes, 50)[-1] if len(rows) >= 50 else _ema(closes, 30)[-1]
    return BULL if fast > slow else BEAR if fast < slow else NEUTRAL


TDT_MARKS = (1, 3, 7, 13, 21)


def _tdt_count(rows, atr, current):
    """Candle count from the last confirmed swing pivot (anchor bar = 1)."""
    piv = [p for p in _zigzag(rows, max(atr * 1.8, current * 0.0012)) if not p.get("provisional")]
    if not piv:
        return None
    anchor = piv[-1]
    n = len(rows) - anchor["index"]
    return {"anchor": anchor["index"], "anchor_type": anchor["type"], "count": n,
            "marks": [{"index": anchor["index"] + k - 1, "count": k} for k in TDT_MARKS if anchor["index"] + k - 1 < len(rows)]}


def _tdt_phase(n):
    if n >= 21:
        return "exhaustion"
    if n >= 13:
        return "reversal confirm"
    if 7 <= n <= 9:
        return "retrace window"
    if n >= 10:
        return "late"
    return "early"


def _tdt(parsed, timeframe, own_rows):
    """Time Dilation Theory candle counting (1-3-7-13-21) + top-down bias as context.

    The meaning of "TDT" is not unambiguous in the retail community; Time
    Dilation Theory (ICT-derived candle counting) is the most common reading.
    """
    tech = (parsed or {}).get("technical_context") or {}
    ohlcv = tech.get("ohlcv") or ((parsed or {}).get("raw_series") or {}).get("ohlcv") or {}
    biases: dict[str, str | None] = {}
    tf_rows: dict[str, list[dict[str, Any]]] = {}
    for tf in ("d1", "h4", "h1", "m15"):
        src = ohlcv.get(tf) or ohlcv.get(tf.upper()) or []
        rows = []
        for r in src:
            if not isinstance(r, dict):
                continue
            o, h, l, c = (_num(r.get(k)) for k in ("open", "high", "low", "close"))
            if None in (o, h, l, c):
                continue
            rows.append({"open": o, "high": h, "low": l, "close": c, "datetime": r.get("datetime")})
        use = own_rows if tf == timeframe else rows
        tf_rows[tf] = use
        biases[tf.upper()] = _tf_bias(use)
    known = {k: v for k, v in biases.items() if v}
    atr = _atr(own_rows) or 1.0
    cur = own_rows[-1]["close"]
    own = _tdt_count(own_rows, atr, cur)
    htf_name = {"m15": "h1", "h1": "h4"}.get(timeframe)
    htf = None
    if htf_name and len(tf_rows.get(htf_name, [])) >= 40:
        hr = tf_rows[htf_name]
        htf = _tdt_count(hr, _atr(hr) or atr, hr[-1]["close"])
    if not own:
        return _empty("no anchor pivot", "no confirmed swing pivot to start the candle count")
    n = own["count"]
    head = f"{timeframe.upper()} #{n} · {_tdt_phase(n)}"
    if htf:
        head += f" | {htf_name.upper()} #{htf['count']}"
    nxt = next((k for k in TDT_MARKS if k > n), None)
    arrows = " ".join(f"{k}{'▲' if v == BULL else '▼' if v == BEAR else '■'}" for k, v in known.items())
    detail = (f"candles since the last swing {'low' if own['anchor_type'] == 'L' else 'high'} (anchor = 1); "
              f"next key count {nxt if nxt else '—'}; timing filter, not an entry signal"
              + (f" · top-down bias {arrows}" if arrows else ""))
    return {"status": NEUTRAL, "headline": head, "detail": detail, "items": [], "biases": known,
            "count": n, "marks": own["marks"], "phase": _tdt_phase(n), "htf": htf, "anchor": own["anchor"]}


# -------------------------------------------------------------------- AMDX
def _amdx(rows, atr, current):
    days: dict[Any, list[int]] = {}
    for i, r in enumerate(rows):
        dt = _et(r.get("datetime"))
        if dt:
            days.setdefault(_fx_day(dt), []).append(i)
    if not days:
        return _empty("no session data")
    last_day = sorted(days)[-1]
    idxs = days[last_day]
    asia = [i for i in idxs if _killzone_of(_et(rows[i]["datetime"])) == "ASIA"]
    if len(asia) < 3:
        return _empty("Asia range not built", "no completed Asia session in the window")
    a_hi, a_lo = max(rows[i]["high"] for i in asia), min(rows[i]["low"] for i in asia)
    a_end = asia[-1]
    manip = None
    for i in idxs:
        if i <= a_end:
            continue
        r = rows[i]
        if r["high"] > a_hi + 0.05 * atr:
            manip = {"index": i, "side": "HIGH", "price": r["high"]}
            break
        if r["low"] < a_lo - 0.05 * atr:
            manip = {"index": i, "side": "LOW", "price": r["low"]}
            break
    rng = a_hi - a_lo
    # Quarterly-theory boxes by New York clock: 18-00 A, 00-06 M, 06-12 D, 12-18 X.
    # The letters name the time slot; the headline phase above is what price did.
    slots: dict[str, list[int]] = {}
    for i in idxs:
        hour = _et(rows[i]["datetime"]).hour
        slots.setdefault("AMDX"[((hour - 18) % 24) // 6], []).append(i)
    quarters = [
        {"label": label, "i0": part[0], "i1": part[-1],
         "high": max(rows[i]["high"] for i in part), "low": min(rows[i]["low"] for i in part)}
        for label, part in slots.items()
    ]
    base = {"items": [], "asia": {"i0": asia[0], "i1": a_end, "high": a_hi, "low": a_lo},
            "quarters": quarters}
    if not manip:
        return {**base, "status": NEUTRAL, "headline": f"A · range {_fmt(rng)}",
                "detail": "Accumulation: Asia range is built; no London sweep yet"}
    back_inside = any(a_lo <= rows[i]["close"] <= a_hi for i in idxs if i >= manip["index"])
    side = BEAR if manip["side"] == "HIGH" else BULL
    t1 = a_lo if side == BEAR else a_hi
    x1 = a_lo - rng if side == BEAR else a_hi + rng
    done = (current <= t1) if side == BEAR else (current >= t1)
    phase = "X" if (current <= x1 if side == BEAR else current >= x1) else "D" if done else "M→D" if back_inside else "M"
    return {**base, "status": side if back_inside else NEUTRAL,
            "headline": f"{phase} · {manip['side'].lower()} swept → {_fmt(t1)}",
            "detail": "Asia range swept in London then reclaimed; distribution targets the opposite side, X = one range-width extension",
            "manip": manip, "targets": {"d": t1, "x": x1}, "side": side, "phase": phase}


# ------------------------------------------------------------ TURTLE SOUP
def _turtle(rows, atr, current, lookback=20, scan=12):
    n = len(rows)
    for i in range(n - 1, max(lookback + 4, n - scan) - 1, -1):
        base = rows[i - lookback:i - 3]
        if not base:
            continue
        hi, lo = max(r["high"] for r in base), min(r["low"] for r in base)
        r = rows[i]
        if r["high"] > hi and r["close"] < hi:
            return {"status": BEAR, "headline": f"sell soup @ {_fmt(hi)}",
                    "detail": f"{lookback}-bar high broken then closed back inside (Raschke Turtle Soup)",
                    "items": [], "level": hi, "index": i, "stop": r["high"], "side": BEAR}
        if r["low"] < lo and r["close"] > lo:
            return {"status": BULL, "headline": f"buy soup @ {_fmt(lo)}",
                    "detail": f"{lookback}-bar low broken then closed back inside (Raschke Turtle Soup)",
                    "items": [], "level": lo, "index": i, "stop": r["low"], "side": BULL}
    return _empty("no false break", f"no {lookback}-bar extreme was swept and rejected recently")


# --------------------------------------------------------------- LIQUIDITY
def _liquidity(rows, atr, current, highs, lows, ict):
    pools = _liquidity_pools(rows, highs, lows, atr, current)
    items = [dict(p, source="POOL") for p in pools]
    if ict.get("pdh") is not None:
        items.append({"side": "BSL", "level": ict["pdh"], "swept": current > ict["pdh"], "touches": 1, "source": "PDH"})
    if ict.get("pdl") is not None:
        items.append({"side": "SSL", "level": ict["pdl"], "swept": current < ict["pdl"], "touches": 1, "source": "PDL"})
    live = [x for x in items if not x.get("swept")]
    up = sorted([x for x in live if x["level"] > current], key=lambda x: x["level"] - current)
    dn = sorted([x for x in live if x["level"] < current], key=lambda x: current - x["level"])
    parts = []
    if up:
        parts.append(f"BSL {_fmt(up[0]['level'])}")
    if dn:
        parts.append(f"SSL {_fmt(dn[0]['level'])}")
    if not items:
        return _empty("no pools")
    nearest = None
    if up and dn:
        nearest = up[0] if up[0]["level"] - current < current - dn[0]["level"] else dn[0]
    status = (BULL if nearest and nearest["side"] == "BSL" else BEAR if nearest else NEUTRAL)
    return {"status": status, "headline": " · ".join(parts) or "all swept",
            "detail": "BSL/SSL = clustered equal highs/lows and previous-day extremes; status points to the nearer unswept pool",
            "items": items, "up": up[:2], "down": dn[:2]}


# -------------------------------------------------------------- CONFLUENCE
# Techniques in one family are derived from the same prices, so they are not
# independent confirmation of each other.
EVIDENCE_FAMILY = {
    "MSNR": "SWING", "LIQUIDITY": "SWING", "TURTLE": "SWING", "WYCKOFF": "SWING",
    "SMC": "IMBALANCE", "ICT": "IMBALANCE", "CRT": "CANDLE_RANGE", "AMDX": "SESSION",
}


def _confluence(results, atr, current):
    cand: list[tuple[float, float, str, str]] = []  # (low, high, tech, label)

    def add(lo, hi, tech, label):
        if lo is not None and hi is not None:
            cand.append((min(lo, hi), max(lo, hi), tech, label))

    smc = results["SMC"]
    for ob in smc.get("order_blocks", []):
        add(ob["low"], ob["high"], "SMC", "OB")
    for z in smc.get("fvg", []):
        add(z["low"], z["high"], "SMC", "FVG")
    ict = results["ICT"]
    if ict.get("ote"):
        add(ict["ote"]["low"], ict["ote"]["high"], "ICT", "OTE")
    for key, label in (("pdh", "PDH"), ("pdl", "PDL")):
        if ict.get(key) is not None:
            add(ict[key], ict[key], "ICT", label)
    crt = results["CRT"]
    if crt.get("c1"):
        add(crt["c1"]["high"], crt["c1"]["high"], "CRT", "C1H")
        add(crt["c1"]["low"], crt["c1"]["low"], "CRT", "C1L")
        add(crt["eq"], crt["eq"], "CRT", "C1 50%")
    wy = results["WYCKOFF"]
    if wy.get("range"):
        add(wy["range"]["high"], wy["range"]["high"], "WYCKOFF", "range hi")
        add(wy["range"]["low"], wy["range"]["low"], "WYCKOFF", "range lo")
    for lv in results["MSNR"].get("levels", []):
        add(lv["price"], lv["price"], "MSNR", lv["kind"])
    am = results["AMDX"]
    if am.get("asia"):
        add(am["asia"]["high"], am["asia"]["high"], "AMDX", "Asia hi")
        add(am["asia"]["low"], am["asia"]["low"], "AMDX", "Asia lo")
    ts = results["TURTLE"]
    if ts.get("level") is not None:
        add(ts["level"], ts["level"], "TURTLE", "soup")
    for it in results["LIQUIDITY"].get("items", []):
        if not it.get("swept"):
            add(it["level"], it["level"], "LIQUIDITY", it["side"])

    tol = max(atr * 0.35, 0.8)
    cand.sort(key=lambda x: (x[0] + x[1]) / 2)
    clusters: list[list[tuple[float, float, str, str]]] = []
    for c in cand:
        mid = (c[0] + c[1]) / 2
        anchor = (clusters[-1][0][0] + clusters[-1][0][1]) / 2 if clusters else None
        if anchor is not None and mid - anchor <= tol * 1.6:
            clusters[-1].append(c)
        else:
            clusters.append([c])
    out = []
    for cl in clusters:
        techs = sorted({c[2] for c in cl})
        if len(techs) < 2:
            continue
        lo, hi = min(c[0] for c in cl), max(c[1] for c in cl)
        mid = (lo + hi) / 2
        out.append({
            "low": lo, "high": hi, "mid": mid, "score": len({EVIDENCE_FAMILY.get(t, t) for t in techs}), "techniques": techs,
            "labels": sorted({c[3] for c in cl}), "side": "ABOVE" if mid > current else "BELOW",
            "distance": 0.0 if lo <= current <= hi else min(abs(current - lo), abs(current - hi)),
        })
    out.sort(key=lambda z: (-z["score"], z["distance"]))
    return out[:5]


# -------------------------------------------------------------------- MAIN
def analyze(
    rows: list[dict[str, Any]],
    timeframe: str,
    current: float,
    parsed: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run every technique over ``rows`` (oldest first)."""
    tf = str(timeframe).lower()
    if len(rows) < 40:
        return {"status": "INSUFFICIENT_DATA", "techniques": {}, "confluence": [], "atr": None}
    atr = _atr(rows) or max((rows[-1]["high"] - rows[-1]["low"]), 0.5)
    highs, lows = _confirmed_pivots(rows, 4, 3)
    smc = _smc(rows, atr, current, highs, lows)
    bias = smc["status"]
    ict = _ict(rows, atr, current, highs, lows, bias)
    res = {
        "SMC": smc,
        "ICT": ict,
        "CRT": _crt(rows, atr, current, tf),
        "ELLIOTT": _elliott(rows, atr, current),
        "WYCKOFF": _wyckoff(rows, atr, current),
        "MSNR": _msnr(rows, atr, current),
        "TDT": _tdt(parsed, tf, rows),
        "AMDX": _amdx(rows, atr, current),
        "TURTLE": _turtle(rows, atr, current),
        "LIQUIDITY": _liquidity(rows, atr, current, highs, lows, ict),
    }
    return {
        "status": "OK", "timeframe": tf.upper(), "atr": atr, "current": current,
        "techniques": res, "confluence": _confluence(res, atr, current),
        "version": "technique-engine-v2",
    }
