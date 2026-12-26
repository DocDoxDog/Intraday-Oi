"""Deterministic XAU/USD technical context for the analyst.
All derived metrics are explicit and remain UNKNOWN when source data is missing.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone, timedelta
import requests
import time

from src.auction import build_auction_profile

API_URL = "https://api.twelvedata.com/time_series"
BANGKOK_TZ = timezone(timedelta(hours=7))

REQUIRED_TIMEFRAMES = ("h4", "h1", "m15", "m5")
OPTIONAL_TIMEFRAMES = ("m30", "m1", "d1")
TIMEFRAME_INTERVALS = {
    "h4": "4h",
    "h1": "1h",
    "m30": "30min",
    "m15": "15min",
    "m5": "5min",
    "m1": "1min",
    "d1": "1day",
}
TRANSIENT_HTTP_STATUSES = {408, 425, 429, 500, 502, 503, 504}


def _num(value):
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def _parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BANGKOK_TZ)


def _ema(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    k = 2 / (period + 1)
    value = sum(values[:period]) / period
    for price in values[period:]:
        value = price * k + value * (1 - k)
    return round(value, 5)


def _atr(candles: list[dict], period: int = 14) -> float | None:
    if len(candles) < period + 1:
        return None
    true_ranges = []
    for previous, current in zip(candles[-period-1:-1], candles[-period:]):
        true_ranges.append(
            max(
                current["high"] - current["low"],
                abs(current["high"] - previous["close"]),
                abs(current["low"] - previous["close"]),
            )
        )
    return round(sum(true_ranges) / period, 5)


def _session_vwap(candles: list[dict]) -> float | None:
    if not candles:
        return None
    last_dt = _parse_dt(candles[-1].get("datetime"))
    if last_dt is None:
        return None
    day = last_dt.date()
    selected = [x for x in candles if (_parse_dt(x.get("datetime")) or last_dt).date() == day]
    if not selected or any(_num(x.get("volume")) is None or _num(x.get("volume")) <= 0 for x in selected):
        return None
    total_volume = sum(_num(x["volume"]) or 0 for x in selected)
    if total_volume <= 0:
        return None
    weighted = sum(
        ((x["high"] + x["low"] + x["close"]) / 3.0) * (_num(x["volume"]) or 0)
        for x in selected
    )
    return round(weighted / total_volume, 5)



def _rsi(closes: list[float], period: int = 14) -> float | None:
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for a, b in zip(closes[-period-1:-1], closes[-period:]):
        change = b - a
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    return round(100.0 - (100.0 / (1.0 + avg_gain / avg_loss)), 5)


def _bollinger(closes: list[float], period: int = 20, deviations: float = 2.0) -> dict[str, float | None]:
    if len(closes) < period:
        return {
            "period": period,
            "deviations": deviations,
            "middle": None,
            "upper": None,
            "lower": None,
            "bandwidth": None,
            "percent_b": None,
        }
    window = closes[-period:]
    mean = sum(window) / period
    variance = sum((x - mean) ** 2 for x in window) / period
    std = variance ** 0.5
    upper = mean + deviations * std
    lower = mean - deviations * std
    bandwidth = ((upper - lower) / mean * 100.0) if mean else None
    last = closes[-1]
    percent_b = ((last - lower) / (upper - lower)) if upper != lower else None
    return {
        "period": period,
        "deviations": deviations,
        "middle": round(mean, 5),
        "upper": round(upper, 5),
        "lower": round(lower, 5),
        "bandwidth": round(bandwidth, 5) if bandwidth is not None else None,
        "percent_b": round(percent_b, 5) if percent_b is not None else None,
    }


def _pivot_sequence(candles: list[dict], left: int = 2, right: int = 2) -> dict:
    highs, lows = [], []
    for i in range(left, len(candles) - right):
        h = candles[i]["high"]
        lo = candles[i]["low"]
        if h >= max(x["high"] for x in candles[i-left:i+right+1]):
            highs.append((i, h))
        if lo <= min(x["low"] for x in candles[i-left:i+right+1]):
            lows.append((i, lo))
    return {"highs": highs, "lows": lows}


def _choch(candles: list[dict]) -> str:
    piv = _pivot_sequence(candles)
    if len(piv["highs"]) < 2 or len(piv["lows"]) < 2:
        return "none"
    last_close = candles[-1]["close"]
    h1, h2 = piv["highs"][-2][1], piv["highs"][-1][1]
    l1, l2 = piv["lows"][-2][1], piv["lows"][-1][1]
    if l2 < l1 and last_close > h2:
        return "bullish_choch"
    if h2 > h1 and last_close < l2:
        return "bearish_choch"
    return "none"


def _divergence(candles: list[dict]) -> dict:
    closes = [x["close"] for x in candles]
    rsi = _rsi(closes, 14)
    if rsi is None or len(closes) < 40:
        return {"type": "none", "status": "INSUFFICIENT"}
    # Conservative regular divergence: compare two confirmed swing points.
    piv = _pivot_sequence(candles)
    result = {"type": "none", "status": "AVAILABLE"}
    if len(piv["lows"]) >= 2:
        i1, p1 = piv["lows"][-2]
        i2, p2 = piv["lows"][-1]
        r1 = _rsi(closes[:i1+1], 14)
        r2 = _rsi(closes[:i2+1], 14)
        if r1 is not None and r2 is not None and p2 < p1 and r2 > r1:
            result = {"type": "bullish_regular", "status": "DETECTED"}
    if result["type"] == "none" and len(piv["highs"]) >= 2:
        i1, p1 = piv["highs"][-2]
        i2, p2 = piv["highs"][-1]
        r1 = _rsi(closes[:i1+1], 14)
        r2 = _rsi(closes[:i2+1], 14)
        if r1 is not None and r2 is not None and p2 > p1 and r2 < r1:
            result = {"type": "bearish_regular", "status": "DETECTED"}
    return result

def _structure(candles: list[dict]) -> dict:
    highs = [x["high"] for x in candles]
    lows = [x["low"] for x in candles]
    closes = [x["close"] for x in candles]
    last = candles[-1]
    ema50 = _ema(closes, 50)
    ema200 = _ema(closes, 200)
    previous = candles[-2] if len(candles) > 1 else last
    trend = "neutral"
    if ema50 is not None and ema200 is not None:
        if last["close"] > ema50 > ema200:
            trend = "bullish"
        elif last["close"] < ema50 < ema200:
            trend = "bearish"

    lookback = candles[-21:-1] if len(candles) > 21 else candles[:-1]
    prior_high = max((x["high"] for x in lookback), default=last["high"])
    prior_low = min((x["low"] for x in lookback), default=last["low"])
    sweep = "none"
    if last["high"] > prior_high and last["close"] < prior_high:
        sweep = "buy_side_sweep"
    elif last["low"] < prior_low and last["close"] > prior_low:
        sweep = "sell_side_sweep"

    bos = "none"
    if last["close"] > prior_high:
        bos = "bullish_bos"
    elif last["close"] < prior_low:
        bos = "bearish_bos"

    fvg = None
    order_block = None
    if len(candles) >= 3:
        a, _, c = candles[-3:]
        if a["high"] < c["low"]:
            fvg = {"side": "bullish", "low": a["high"], "high": c["low"]}
        elif a["low"] > c["high"]:
            fvg = {"side": "bearish", "low": c["high"], "high": a["low"]}

    # Simple, source-bound order block: the last opposite candle before the
    # most recent confirmed BOS. It is a retest zone, not an automatic entry.
    bos = "none"
    if last["close"] > prior_high:
        bos = "bullish_bos"
    elif last["close"] < prior_low:
        bos = "bearish_bos"
    lookback = candles[-13:-1]
    if bos == "bullish_bos":
        for row in reversed(lookback):
            if row["close"] < row["open"]:
                order_block = {
                    "side": "BULLISH",
                    "low": row["low"],
                    "high": max(row["open"], row["close"]),
                    "source": "LAST_BEARISH_CANDLE_BEFORE_BOS",
                    "datetime": row.get("datetime"),
                }
                break
    elif bos == "bearish_bos":
        for row in reversed(lookback):
            if row["close"] > row["open"]:
                order_block = {
                    "side": "BEARISH",
                    "low": min(row["open"], row["close"]),
                    "high": row["high"],
                    "source": "LAST_BULLISH_CANDLE_BEFORE_BOS",
                    "datetime": row.get("datetime"),
                }
                break

    swing_high = max(highs[-50:]) if highs else None
    swing_low = min(lows[-50:]) if lows else None
    span = (swing_high - swing_low) if swing_high is not None and swing_low is not None else None
    fib = {
        "swing_high": round(swing_high, 5) if swing_high is not None else None,
        "swing_low": round(swing_low, 5) if swing_low is not None else None,
        # Legacy fields keep the historical high-to-low convention.
        "retracement_62": round(swing_high - span * 0.62, 5) if span is not None else None,
        "retracement_79": round(swing_high - span * 0.79, 5) if span is not None else None,
        # Directional OTE geometry prevents a bearish setup from using a
        # bullish retracement level by accident.
        "retracement_62_bullish": round(swing_high - span * 0.62, 5) if span is not None else None,
        "retracement_79_bullish": round(swing_high - span * 0.79, 5) if span is not None else None,
        "retracement_62_bearish": round(swing_low + span * 0.62, 5) if span is not None else None,
        "retracement_79_bearish": round(swing_low + span * 0.79, 5) if span is not None else None,
    }

    momentum_5 = round(last["close"] - closes[-6], 5) if len(closes) >= 6 else None
    momentum_pct_5 = round((last["close"] / closes[-6] - 1) * 100, 5) if len(closes) >= 6 and closes[-6] else None

    ema14 = _ema(closes, 14)
    ema21 = _ema(closes, 21)
    ema34 = _ema(closes, 34)
    rsi21 = _rsi(closes, 21)
    rsi34 = _rsi(closes, 34)
    bollinger = _bollinger(closes, 20, 2.0)
    ema_stack = "unknown"
    if None not in (ema14, ema21, ema34):
        if ema14 > ema21 > ema34:
            ema_stack = "bullish"
        elif ema14 < ema21 < ema34:
            ema_stack = "bearish"
        else:
            ema_stack = "mixed"

    return {
        "timestamp": last.get("datetime"),
        "close": last["close"],
        "ema50": ema50,
        "ema200": ema200,
        "ema14": ema14,
        "ema21": ema21,
        "ema34": ema34,
        "ema_alignment": ema_stack,
        "rsi14": _rsi(closes, 14),
        "rsi21": rsi21,
        "rsi34": rsi34,
        "bollinger": bollinger,
        "trend": trend,
        "sweep": sweep,
        "bos": bos,
        "choch": _choch(candles),
        "rsi14": _rsi(closes, 14),
        "divergence": _divergence(candles),
        "fvg": fvg,
        "order_block": order_block,
        "fibonacci": fib,
        "previous_close": previous["close"],
        "prior_high": prior_high,
        "prior_low": prior_low,
        "atr14": _atr(candles, 14),
        "vwap": _session_vwap(candles),
        "latest_volume": _num(last.get("volume")),
        "volume_source_available": all(_num(x.get("volume")) is not None for x in candles),
        "momentum_5": momentum_5,
        "momentum_pct_5": momentum_pct_5,
    }


def _fetch(symbol: str, interval: str, key: str, outputsize: int = 800) -> list[dict]:
    params = {
        "symbol": symbol,
        "interval": interval,
        "outputsize": outputsize,
        "timezone": "UTC",
        "apikey": key,
    }
    last_error = None
    last_status = None
    last_message = None

    for attempt in range(3):
        try:
            response = requests.get(
                API_URL,
                params=params,
                timeout=(8, 20),
                headers={"Accept": "application/json", "User-Agent": "Intraday-Oi/1.0"},
            )
            last_status = response.status_code
            try:
                data = response.json()
            except ValueError:
                data = {}

            if response.status_code >= 400:
                last_message = (
                    data.get("message") if isinstance(data, dict) else None
                ) or response.text[:300]
                if response.status_code not in TRANSIENT_HTTP_STATUSES:
                    raise RuntimeError(
                        f"Twelve Data HTTP {response.status_code}: {last_message}"
                    )
                raise requests.HTTPError(
                    f"Twelve Data HTTP {response.status_code}: {last_message}",
                    response=response,
                )

            if not isinstance(data, dict):
                raise RuntimeError("Twelve Data returned a non-object JSON payload")

            if data.get("status") == "error" or data.get("code"):
                code = data.get("code")
                message = data.get("message") or str(data)
                last_message = message
                if str(code) in {"408", "425", "429", "500", "502", "503", "504"}:
                    raise requests.HTTPError(
                        f"Twelve Data transient error {code}: {message}"
                    )
                raise RuntimeError(f"Twelve Data error {code or 'UNKNOWN'}: {message}")

            break
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(1.0 * (2 ** attempt))
    else:
        detail = last_message or str(last_error)
        status = f" HTTP {last_status}" if last_status else ""
        raise RuntimeError(
            f"Twelve Data {symbol} {interval} failed after 3 attempts{status}: {detail}"
        )

    values = list(reversed(data.get("values") or []))
    out = []
    for x in values:
        try:
            item = {
                "open": float(x["open"]),
                "high": float(x["high"]),
                "low": float(x["low"]),
                "close": float(x["close"]),
                "datetime": x.get("datetime"),
            }
            if not (
                item["low"] <= min(item["open"], item["close"]) <= max(item["open"], item["close"]) <= item["high"]
                and item["low"] >= 0
            ):
                continue
            volume = _num(x.get("volume"))
            if volume is not None:
                item["volume"] = volume
            out.append(item)
        except (KeyError, TypeError, ValueError):
            continue

    if not out:
        raise RuntimeError(f"ไม่มี OHLC สำหรับ {symbol} {interval}")

    dedup = {}
    for row in out:
        stamp = str(row.get("datetime") or "").strip()
        if stamp:
            dedup[stamp] = row
    out = sorted(dedup.values(), key=lambda row: row.get("datetime") or "")
    if len(out) < 20:
        raise RuntimeError(f"OHLC quality gate: {symbol} {interval} มีแท่งใช้งานได้เพียง {len(out)}")
    return out


def _m1_refresh_mode() -> str:
    """Return the M1 refresh policy; invalid values fail to the useful default."""
    mode = str(os.environ.get("TWELVEDATA_M1_REFRESH_MODE", "every_heartbeat") or "").strip().lower()
    return mode if mode in {"every_heartbeat", "hourly", "off"} else "every_heartbeat"


def _timeframes_for_refresh(now: datetime | None = None) -> tuple[str, ...]:
    """Refresh M1 with each 15-minute heartbeat so the report can explain the path into send time.

    M1 remains optional for overall data health: an M1 outage must not suppress
    valid H4/H1/M15/M5 structure. Set TWELVEDATA_M1_REFRESH_MODE=hourly or off
    to conserve provider credits on constrained plans.
    """
    if os.environ.get("TWELVEDATA_REFRESH_OPTIONAL", "").strip().lower() in {
        "1", "true", "yes", "on"
    }:
        return REQUIRED_TIMEFRAMES + OPTIONAL_TIMEFRAMES

    now = now or datetime.now(timezone.utc)
    selected = list(REQUIRED_TIMEFRAMES)
    if now.minute % 30 == 0:
        selected.append("m30")

    m1_mode = _m1_refresh_mode()
    if m1_mode == "every_heartbeat" or (m1_mode == "hourly" and now.minute == 0):
        selected.append("m1")

    if now.hour == 0 and now.minute == 15:
        selected.append("d1")
    return tuple(selected)


def _empty_structure() -> dict:
    """Stable placeholder for a timeframe that failed independently.

    Missing provider data must not erase valid candles from other timeframes.
    Consumers can distinguish this state through data_quality.
    """
    return {
        "timestamp": None,
        "close": None,
        "ema50": None,
        "ema200": None,
        "ema14": None,
        "ema21": None,
        "ema34": None,
        "ema_alignment": "unknown",
        "rsi14": None,
        "rsi21": None,
        "rsi34": None,
        "bollinger": _bollinger([], 20, 2.0),
        "trend": "neutral",
        "sweep": "none",
        "bos": "none",
        "choch": "none",
        "divergence": {"type": "none", "status": "INSUFFICIENT"},
        "fvg": None,
        "order_block": None,
        "fibonacci": {
            "swing_high": None,
            "swing_low": None,
            "retracement_62": None,
            "retracement_79": None,
            "retracement_62_bullish": None,
            "retracement_79_bullish": None,
            "retracement_62_bearish": None,
            "retracement_79_bearish": None,
        },
        "previous_close": None,
        "prior_high": None,
        "prior_low": None,
        "atr14": None,
        "vwap": None,
        "latest_volume": None,
        "volume_source_available": False,
        "momentum_5": None,
        "momentum_pct_5": None,
    }


def build_context(api_key: str | None = None, symbol: str | None = None) -> dict:
    key = api_key or os.environ.get("TWELVEDATA_API_KEY", "")
    if not key:
        raise RuntimeError("TWELVEDATA_API_KEY ไม่ได้ตั้งค่า")
    symbol = symbol or os.environ.get("TWELVEDATA_SYMBOL", "XAU/USD")
    result = {
        "source": "twelve_data",
        "symbol": symbol,
        "timeframes": {},
        "ohlcv": {},
        "fetch_errors": {},
    }
    candles_by_tf: dict[str, list[dict]] = {}

    refresh_timeframes = _timeframes_for_refresh()
    result["refresh_policy"] = {
        "required": list(REQUIRED_TIMEFRAMES),
        "optional": list(OPTIONAL_TIMEFRAMES),
        "m1_mode": _m1_refresh_mode(),
        "requested": list(refresh_timeframes),
        "skipped": [name for name in TIMEFRAME_INTERVALS if name not in refresh_timeframes],
    }

    # Required chart/confirmation timeframes are always attempted. Optional
    # history is staggered so a D1/M1/M30 failure cannot suppress M15/H1/SMC.
    for name, interval in TIMEFRAME_INTERVALS.items():
        if name not in refresh_timeframes:
            candles_by_tf[name] = []
            result["timeframes"][name] = _empty_structure()
            continue

        try:
            candles = _fetch(symbol, interval, key)
        except Exception as exc:
            candles = []
            result["fetch_errors"][name] = {
                "interval": interval,
                "error": type(exc).__name__,
                "message": str(exc),
            }
            print(
                f"⚠️ Twelve Data OHLC {name.upper()} unavailable; preserving other timeframes: "
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )

        candles_by_tf[name] = candles
        result["timeframes"][name] = _structure(candles) if candles else _empty_structure()
        if candles:
            result["ohlcv"][name] = candles

    if not any(candles_by_tf.values()):
        details = ", ".join(
            f"{name}={info.get('error')}"
            for name, info in (result.get("fetch_errors") or {}).items()
        )
        raise RuntimeError(
            "Twelve Data OHLC unavailable for all timeframes"
            + (f": {details}" if details else "")
        )

    try:
        result["auction"] = build_auction_profile(
            candles_by_tf.get("m5") or [],
            bin_size=float(os.environ.get("AUCTION_BIN_SIZE", "0.5")),
            value_area_pct=float(os.environ.get("AUCTION_VALUE_AREA_PCT", "0.70")),
        )
    except Exception as exc:
        result["auction"] = {
            "version": "auction-v1",
            "status": "UNKNOWN",
            "mode": "BAR_PROXY",
            "approximation": "CALENDAR_DAY_APPROX",
            "error": type(exc).__name__,
        }

    h4 = result["timeframes"].get("h4") or _empty_structure()
    h1 = result["timeframes"].get("h1") or _empty_structure()
    m15 = result["timeframes"].get("m15") or _empty_structure()
    m5 = result["timeframes"].get("m5") or _empty_structure()
    result["confirmation"] = {
        "htf_aligned": (
            h4["trend"] != "neutral"
            and h1["trend"] != "neutral"
            and h4["trend"] == h1["trend"]
        ),
        "bias": h4["trend"] if h4["trend"] == h1["trend"] else "mixed",
        "m15_m5_aligned": (
            m15["trend"] != "neutral"
            and m5["trend"] != "neutral"
            and m15["trend"] == m5["trend"]
        ),
    }

    quality = {}
    for name, candles in candles_by_tf.items():
        if not candles:
            quality[name] = {
                "bars": 0,
                "duplicates": 0,
                "future_bars": 0,
                "latest": None,
                "status": "SKIPPED" if name not in refresh_timeframes else "DEGRADED",
            }
            continue
        stamps = [_parse_dt(x.get("datetime")) for x in candles]
        valid_stamps = [x for x in stamps if x is not None]
        duplicate_count = len(valid_stamps) - len(set(valid_stamps))
        future_count = sum(1 for x in valid_stamps if x > datetime.now(BANGKOK_TZ))
        quality[name] = {
            "bars": len(candles),
            "duplicates": duplicate_count,
            "future_bars": future_count,
            "latest": valid_stamps[-1].isoformat() if valid_stamps else None,
            "status": "VALID" if duplicate_count == 0 and future_count == 0 else "DEGRADED",
        }

    required_quality = {name: quality[name] for name in REQUIRED_TIMEFRAMES}
    optional_quality = {name: quality[name] for name in OPTIONAL_TIMEFRAMES}
    result["data_quality"] = {
        "version": "ohlcv-quality-v2",
        "source": "twelve_data",
        "status": "VALID" if all(
            item["status"] == "VALID" for item in required_quality.values()
        ) else "DEGRADED",
        "required_timeframes": required_quality,
        "optional_timeframes": optional_quality,
        "timeframes": quality,
        "fetch_errors": result["fetch_errors"],
        "skipped_timeframes": result["refresh_policy"]["skipped"],
    }
    return result

