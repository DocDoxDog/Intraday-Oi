"""Central LLM adapter for Intraday-Oi.

Intraday-Oi owns the complete supaBOT-compatible governed LLM path locally.

The repository owns deterministic calculations, routing, structured output, verification, and telemetry; no separate supaBOT checkout is required.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from .deep_reasoning import build_deep_reasoning_context
from .market_state import desk_note_schedule
from .decision_object import ImmutableDecisionObject
from .trade_plan_engine import build_trade_execution_plan
from .llm_gateway import _schema_version_for_task

try:
    from .local_supabot import LocalSupaBOTError, generate_market_narrative
except ImportError:
    from local_supabot import LocalSupaBOTError, generate_market_narrative


DEFAULT_GATEWAY_PATH = "/internal/v1/llm/generate"
TASK = "market.analyst_v3"
PROMPT_VERSION = "intraday-oi-market-analyst-v5-unified-market-story-v1"
DATASET_VERSION = "quikstrike-oi-view-v2"
CALCULATION_VERSION = "intraday-oi-calcs-v1"


class SupaBOTLLMError(RuntimeError):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise SupaBOTLLMError("INVALID_AS_OF") from exc
    if dt.tzinfo is None:
        raise SupaBOTLLMError("AS_OF_TIMEZONE_REQUIRED")
    return dt.astimezone(timezone.utc).isoformat()


def _product(parsed: dict[str, Any]) -> str:
    explicit = parsed.get("product_symbol")
    if explicit:
        return str(explicit).upper()
    raw = parsed.get("raw_series") or {}
    product = raw.get("product")
    if isinstance(product, dict) and product.get("symbol"):
        return str(product["symbol"]).upper()
    contract = str(parsed.get("contract") or "").upper()
    match = re.search(r"\b(GC|SI|CL|ES|NQ)\b", contract)
    if match:
        return match.group(1)
    raise SupaBOTLLMError("PRODUCT_UNRESOLVED")


def _level_candidates(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """Build the finite set of price references the analyst is allowed to use."""
    raw = parsed.get("raw_series") or {}
    gex = raw.get("gex") or {}
    rows = raw.get("strike_rows") or []
    levels: list[dict[str, Any]] = []

    def to_display_price(price: Any) -> Any:
        if not isinstance(price, (int, float)) or price <= 0:
            return None
        future_price = parsed.get("future_price")
        cfd_price = parsed.get("cfd_price")
        if isinstance(future_price, (int, float)) and isinstance(cfd_price, (int, float)):
            return round(float(price) - float(future_price) + float(cfd_price), 5)
        return float(price)

    def add(level_id: str, price: Any, reason: str, source: str) -> None:
        display_price = to_display_price(price)
        if display_price is not None:
            levels.append({
                "id": level_id,
                "price": display_price,
                "reason": reason,
                "source": source,
            })

    current_price = parsed.get("cfd_price", parsed.get("future_price"))
    if isinstance(current_price, (int, float)) and current_price > 0:
        levels.append({
            "id": "price:current",
            "price": round(float(current_price), 5),
            "reason": "current reference price",
            "source": "parsed.current",
        })

    # Options/GEX references.
    add("gex:gamma_flip", gex.get("gamma_flip"), "cumulative GEX crossing", "raw_series.gex")
    add("gex:call_wall", gex.get("call_wall"), "largest positive call GEX strike", "raw_series.gex")
    add("gex:put_wall", gex.get("put_wall"), "largest negative put GEX strike", "raw_series.gex")
    add("gex:max_abs_net", gex.get("max_abs_gex_strike"), "largest absolute net GEX strike", "raw_series.gex")

    gamma = raw.get("multi_expiry_gamma") or {}
    zones = raw.get("multi_expiry_gamma_zones") or {}
    add("gamma:highest_positive", zones.get("highest_positive_gamma"), "highest aggregate positive gamma concentration", "raw_series.multi_expiry_gamma")
    add("gamma:highest_negative", zones.get("highest_negative_gamma"), "highest aggregate negative gamma concentration", "raw_series.multi_expiry_gamma")
    for prefix, items in (
        ("gamma:positive", zones.get("positive_concentrations") or []),
        ("gamma:negative", zones.get("negative_concentrations") or []),
    ):
        for item in items[:10]:
            if isinstance(item, dict):
                strike = item.get("strike")
                slug = str(strike).replace(".", "p")
                add(
                    f"{prefix}:{slug}",
                    strike,
                    "multi-expiry GEX concentration",
                    "raw_series.multi_expiry_gamma",
                )

    ranked = sorted(
        (
            row for row in rows
            if isinstance(row, dict) and isinstance(row.get("strike"), (int, float))
        ),
        key=lambda row: abs(float(row.get("net_gex") or 0)),
        reverse=True,
    )
    for row in ranked[:20]:
        strike = float(row["strike"])
        slug = ("%.8f" % strike).rstrip("0").rstrip(".").replace("-", "m").replace(".", "p")
        add(
            f"gex:strike:{slug}",
            strike,
            "deterministic net GEX strike",
            "raw_series.gex.rows",
        )

    # Market-state levels are already normalized to CFD coordinates and are
    # authoritative candidates for the analyst; do not force the model to
    # reconstruct them from raw Futures strikes.
    market_state = raw.get("market_state") or {}
    state_levels = market_state.get("levels") or {}
    for level_id, value in state_levels.items():
        if isinstance(value, (int, float)):
            levels.append({
                "id": f"market_state:{level_id}",
                "price": round(float(value), 5),
                "reason": "deterministic normalized CFD level",
                "source": "raw_series.market_state.levels",
            })

    gamma_state = market_state.get("gamma") or {}
    gamma_mean = gamma_state.get("gamma_mean")
    if isinstance(gamma_mean, (int, float)):
        levels.append({
            "id": "gamma:mean",
            "price": round(float(gamma_mean), 5) if parsed.get("cfd_price") is not None else None,
            "reason": "deterministic gamma mean",
            "source": "raw_series.market_state.gamma",
        })
    for item in gamma_state.get("acceleration_zones") or []:
        strike = item.get("strike_futures") if isinstance(item, dict) else None
        if isinstance(strike, (int, float)):
            converted = to_display_price(strike)
            if converted is not None:
                levels.append({
                    "id": f"gamma:acceleration:{strike}",
                    "price": converted,
                    "reason": "deterministic gamma acceleration zone",
                    "source": "raw_series.market_state.gamma",
                })

    # Technical prices are deterministic Twelve Data evidence and live in CFD
    # coordinates already. They are references, not automatic support/resistance.
    technical = parsed.get("technical_context") or {}
    timeframes = technical.get("timeframes") or {}
    technical_keys = (
        "ema50", "ema200", "previous_close", "prior_high", "prior_low",
        "swing_high", "swing_low",
    )
    for tf, context in timeframes.items():
        if not isinstance(context, dict):
            continue
        for key in technical_keys:
            add(
                f"technical:{tf}:{key}",
                context.get(key),
                f"{tf.upper()} {key.replace('_', ' ')}",
                f"technical_context.{tf}",
            )
        fib = context.get("fibonacci") or {}
        for key in ("retracement_62", "retracement_79"):
            add(
                f"technical:{tf}:fib:{key}",
                fib.get(key),
                f"{tf.upper()} Fibonacci {key}",
                f"technical_context.{tf}.fibonacci",
            )
        fvg = context.get("fvg") or {}
        if isinstance(fvg, dict):
            add(
                f"technical:{tf}:fvg_low",
                fvg.get("low"),
                f"{tf.upper()} FVG low",
                f"technical_context.{tf}.fvg",
            )
            add(
                f"technical:{tf}:fvg_high",
                fvg.get("high"),
                f"{tf.upper()} FVG high",
                f"technical_context.{tf}.fvg",
            )

    return levels


def _json_safe(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except Exception:
        return str(value)



def _reference_label(dt: datetime, now: datetime) -> str:
    """Give a human label to a historical anchor without hard-coding its use."""
    local = dt.astimezone(timezone.utc).astimezone(timezone.utc)
    age_hours = max(0.0, (now - dt).total_seconds() / 3600.0)
    # Session language is descriptive only; the selector below decides whether
    # this anchor is actually useful for the current story.
    if age_hours <= 1.75:
        return "ชั่วโมงก่อน"
    if age_hours <= 3.25:
        return "ช่วงก่อนหน้า"
    if dt.date() != now.date():
        return "คืนก่อน" if now.hour < 10 else "วันก่อน"
    return "ช่วงก่อนหน้า"


def _session_identity(row: dict[str, Any] | None, captured_at: Any = None) -> str | None:
    """Return an explicit session identity when supplied; otherwise use the desk-session bucket."""
    row = row or {}
    raw = row.get("raw_series") or {}
    state = raw.get("market_state") or {}
    for source in (row, raw, state):
        for key in ("session_key", "session_id", "session_name", "trading_session", "session"):
            value = source.get(key) if isinstance(source, dict) else None
            if value not in (None, ""):
                return str(value)
    # Fallback only identifies the session; it does not choose a reference by clock.
    # The selector below chooses the previous session/day/latest row from this identity.
    try:
        return f"DESK:{desk_note_schedule(captured_at).get('slot')}"
    except Exception:
        return None


def _snapshot_for_history(row: Any) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    raw = row.get("raw_series") or {}
    totals = raw.get("totals") or {}
    gex = raw.get("gex") or {}
    state = raw.get("market_state") or {}
    volatility = state.get("volatility") or {}
    gamma = state.get("gamma") or {}
    captured_at = row.get("captured_at") or row.get("observed_at")
    return {
        "captured_at": captured_at,
        "future_price": row.get("future_price"),
        "cfd_price": row.get("cfd_price"),
        "vol": row.get("vol"),
        "dte": row.get("dte") if row.get("dte") is not None else raw.get("dte"),
        "oi_put": totals.get("open_interest_view_put", totals.get("open_interest_put")),
        "oi_call": totals.get("open_interest_view_call", totals.get("open_interest_call")),
        "oi_total": totals.get("open_interest_view_total", totals.get("open_interest_total")),
        "churn": totals.get("churn"),
        "gex_net": gex.get("net_gex"),
        "gamma_flip": gex.get("gamma_flip") if gex.get("gamma_flip") is not None else gamma.get("gamma_flip"),
        "call_wall": gex.get("call_wall") if gex.get("call_wall") is not None else gamma.get("call_wall"),
        "put_wall": gex.get("put_wall") if gex.get("put_wall") is not None else gamma.get("put_wall"),
        "iv_skew": volatility.get("skew"),
        "gamma_regime": "NEGATIVE" if isinstance(gex.get("net_gex"), (int, float)) and gex.get("net_gex") < 0 else "POSITIVE" if isinstance(gex.get("net_gex"), (int, float)) and gex.get("net_gex") > 0 else "UNKNOWN",
        "liquidity_gate": (state.get("liquidity") or {}).get("gate"),
        "preferred_event": (state.get("liquidity") or {}).get("preferred_event"),
        "session_key": _session_identity(row, captured_at),
    }


def _meaningful_change(current: dict[str, Any], base: dict[str, Any]) -> bool:
    def num(v: Any) -> float | None:
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    price = num(current.get("future_price"))
    old_price = num(base.get("future_price"))
    vol = num(current.get("vol"))
    old_vol = num(base.get("vol"))
    gex = num(current.get("gex_net"))
    old_gex = num(base.get("gex_net"))
    if price is not None and old_price is not None and abs(price - old_price) >= 0.25:
        return True
    if vol is not None and old_vol is not None and abs(vol - old_vol) >= 0.15:
        return True
    if gex is not None and old_gex is not None and ((gex < 0) != (old_gex < 0) or abs(gex - old_gex) > 1.0):
        return True
    for key in ("gamma_flip", "call_wall", "put_wall"):
        a, b = num(current.get(key)), num(base.get(key))
        if a is not None and b is not None and abs(a - b) >= 1.0:
            return True
    for key in ("oi_put", "oi_call", "oi_total", "churn"):
        a, b = num(current.get(key)), num(base.get(key))
        if a is not None and b is not None and abs(a - b) > 0:
            return True
    if current.get("liquidity_gate") != base.get("liquidity_gate") or current.get("preferred_event") != base.get("preferred_event"):
        return True
    return False


def _select_smart_reference(
    now_row: dict[str, Any],
    candidates: list[dict[str, Any]],
    *,
    now_dt: datetime | None,
) -> dict[str, Any]:
    """Select reference by market context: session transition -> day open -> intraday latest row."""
    current = _snapshot_for_history(now_row) or dict(now_row)
    current_session = current.get("session_key")
    current_date = now_dt.date() if now_dt else None

    def valid(candidate: dict[str, Any] | None) -> dict[str, Any] | None:
        if not candidate:
            return None
        base = candidate.get("baseline")
        if not isinstance(base, dict):
            return None
        captured = base.get("captured_at")
        try:
            dt = datetime.fromisoformat(str(captured).replace("Z", "+00:00")) if captured else None
        except (TypeError, ValueError):
            return None
        if dt is None or dt.tzinfo is None or (now_dt and dt >= now_dt):
            return None
        return candidate

    previous_row = valid(next((c for c in candidates if c.get("kind") == "LATEST_ROW"), None))
    previous_session = valid(next((c for c in candidates if c.get("kind") == "PREVIOUS_SESSION"), None))
    previous_day = valid(next((c for c in candidates if c.get("kind") == "PREVIOUS_DAY"), None))
    session_open = valid(next((c for c in candidates if c.get("kind") == "SESSION_OPEN"), None))

    prev_base = previous_row.get("baseline") if previous_row else None
    prev_session_key = prev_base.get("session_key") if isinstance(prev_base, dict) else None
    prev_dt = None
    if isinstance(prev_base, dict) and prev_base.get("captured_at"):
        try:
            prev_dt = datetime.fromisoformat(str(prev_base["captured_at"]).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            prev_dt = None

    # A new trading day takes precedence over a session transition so the
    # opening snapshot is compared with the prior day, not merely the last
    # overnight/session row.
    if previous_row and current_date and prev_dt and current_date != prev_dt.date():
        mode = "DAY_OPEN"
        chosen = previous_day or previous_session or previous_row
        ref_type = "PREVIOUS_DAY" if previous_day else "PREVIOUS_SESSION" if previous_session else "LATEST_ROW"
        label = "วันก่อน" if previous_day else "session ก่อนหน้า" if previous_session else "รอบก่อนหน้า"
    elif previous_row and current_session and prev_session_key and current_session != prev_session_key:
        mode = "SESSION_TRANSITION"
        # The latest snapshot from the just-ended session is the correct
        # previous-session reference. Fall back only when that row is missing.
        chosen = previous_row or previous_session or previous_day
        ref_type = "PREVIOUS_SESSION" if previous_row or previous_session else "PREVIOUS_DAY"
        label = "session ก่อนหน้า" if previous_row or previous_session else "วันก่อน"
    else:
        mode = "INTRASESSION"
        chosen = previous_row or previous_session or previous_day or session_open
        ref_type = "LATEST_ROW" if previous_row else "PREVIOUS_SESSION" if previous_session else "PREVIOUS_DAY" if previous_day else "SESSION_OPEN" if session_open else "NONE"
        label = "รอบก่อนหน้า" if previous_row else "session ก่อนหน้า" if previous_session else "วันก่อน" if previous_day else "ช่วงเปิด session"

    if not chosen:
        return {
            "status": "UNKNOWN",
            "mode": mode,
            "current_session": current_session,
            "reference_type": "NONE",
            "selected": None,
            "alternatives": [],
            "reason": "ไม่มี historical baseline ที่ใช้งานได้",
        }

    base = chosen.get("baseline") or {}
    selected = dict(chosen)
    selected["label"] = label
    selected["reference_type"] = ref_type
    selected["mode"] = mode
    selected["change"] = {}
    for key in ("future_price", "cfd_price", "vol", "dte", "oi_put", "oi_call", "oi_total", "churn", "gex_net", "gamma_flip", "call_wall", "put_wall", "iv_skew"):
        a = current.get(key)
        b = base.get(key)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            selected["change"][key] = round(float(a) - float(b), 6)
        else:
            selected["change"][key] = None

    selected["meaningful_change"] = _meaningful_change(current, base)
    return {
        "status": "SELECTED",
        "mode": mode,
        "current_session": current_session,
        "reference_type": ref_type,
        "selected": selected,
        "alternatives": [
            {"reference_type": c.get("kind"), "label": c.get("label")}
            for c in candidates
            if c is not chosen and c.get("baseline")
        ][:3],
        "reason": (
            "session เปลี่ยน จึงเทียบกับ session ก่อนหน้า"
            if mode == "SESSION_TRANSITION"
            else "เปิดวันใหม่ จึงเทียบกับวันก่อน"
            if mode == "DAY_OPEN"
            else "อยู่ใน session เดิม จึงเทียบกับ snapshot ล่าสุดก่อนหน้า"
        ),
    }


def _compact_history(parsed: dict[str, Any], history: dict[str, Any] | None) -> dict[str, Any]:
    """Build context-aware comparative history without fixed 10/14/19/21 references."""
    history = history or {}

    raw = parsed.get("raw_series") or {}
    totals = raw.get("totals") or {}
    gex = raw.get("gex") or {}
    state = raw.get("market_state") or {}
    volatility = state.get("volatility") or {}
    now = _snapshot_for_history({
        **parsed,
        "raw_series": raw,
        "captured_at": parsed.get("observed_at") or parsed.get("retrieved_at"),
    }) or {}

    def legacy_snapshot(row: Any) -> dict[str, Any] | None:
        snap = _snapshot_for_history(row)
        if not snap:
            return None
        return snap

    h1 = legacy_snapshot(history.get("hour_ago"))
    h2 = legacy_snapshot(history.get("two_hours_ago"))

    today = history.get("today") or {}
    yesterday = history.get("yesterday") or {}
    today_open = {
        "captured_at": today.get("first_snapshot_time"),
        "future_price": today.get("future_price_open"),
        "vol": today.get("vol_first"),
        "oi_put": (today.get("oi_first") or {}).get("oi_put"),
        "oi_call": (today.get("oi_first") or {}).get("oi_call"),
        "oi_total": (today.get("oi_first") or {}).get("oi_total"),
        "churn": (today.get("oi_first") or {}).get("churn"),
        "gex_net": (today.get("oi_first") or {}).get("gex_net"),
        "gamma_flip": (today.get("oi_first") or {}).get("gamma_flip"),
        "call_wall": (today.get("oi_first") or {}).get("call_wall"),
        "put_wall": (today.get("oi_first") or {}).get("put_wall"),
        "session_key": today.get("session_key") or _session_identity({"session_key": today.get("session_key")}, today.get("first_snapshot_time")),
    } if today.get("first_snapshot_time") else None
    previous_day = {
        "captured_at": yesterday.get("latest_snapshot_time"),
        "future_price": yesterday.get("future_price_last"),
        "vol": yesterday.get("vol_last"),
        "oi_put": (yesterday.get("oi_last") or {}).get("oi_put"),
        "oi_call": (yesterday.get("oi_last") or {}).get("oi_call"),
        "oi_total": (yesterday.get("oi_last") or {}).get("oi_total"),
        "churn": (yesterday.get("oi_last") or {}).get("churn"),
        "gex_net": (yesterday.get("oi_last") or {}).get("gex_net"),
        "gamma_flip": (yesterday.get("oi_last") or {}).get("gamma_flip"),
        "call_wall": (yesterday.get("oi_last") or {}).get("call_wall"),
        "put_wall": (yesterday.get("oi_last") or {}).get("put_wall"),
        "session_key": yesterday.get("session_key"),
    } if yesterday.get("count") else None
    # Prefer a real previous-session aggregate when the history provider supplies one.
    # Fall back to the prior day only when no session-level baseline exists.
    prev_session = legacy_snapshot(history.get("previous_session")) or previous_day

    def delta(base: dict[str, Any] | None) -> dict[str, Any]:
        if not base:
            return {"status": "UNKNOWN"}
        out: dict[str, Any] = {"status": "VALID"}
        for key in ("future_price", "cfd_price", "vol", "dte", "oi_put", "oi_call", "oi_total", "churn", "gex_net", "gamma_flip", "call_wall", "put_wall", "iv_skew"):
            a, b = now.get(key), base.get(key)
            out[key] = round(float(a) - float(b), 6) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None
        return out

    latest_row = h1
    candidates = [
        {"kind": "LATEST_ROW", "label": "รอบก่อนหน้า", "baseline": latest_row},
        {"kind": "SESSION_OPEN", "label": "ช่วงเปิด session", "baseline": today_open},
        {"kind": "PREVIOUS_SESSION", "label": "session ก่อนหน้า", "baseline": prev_session},
        {"kind": "PREVIOUS_DAY", "label": "วันก่อน", "baseline": previous_day},
    ]
    candidates = [c for c in candidates if c.get("baseline")]
    # Parse current timestamp once outside the selector.
    now_dt = None
    try:
        now_dt = datetime.fromisoformat(str(now.get("captured_at")).replace("Z", "+00:00"))
        if now_dt.tzinfo is None:
            now_dt = None
    except (TypeError, ValueError):
        now_dt = None
    reference_selection = _select_smart_reference(now, candidates, now_dt=now_dt)

    def pct_direction(value: Any) -> str:
        if not isinstance(value, (int, float)):
            return "UNKNOWN"
        return "UP" if value > 0 else "DOWN" if value < 0 else "FLAT"

    comparisons = {
        "H-1": {"baseline": h1, "delta": delta(h1)},
        "D-1": {"baseline": previous_day, "delta": delta(previous_day)},
        "PREVIOUS_SESSION": {"baseline": prev_session, "delta": delta(prev_session)},
    }
    transition = {
        "price_vs_h1": pct_direction((comparisons["H-1"]["delta"] or {}).get("future_price")),
        "price_vs_d1": pct_direction((comparisons["D-1"]["delta"] or {}).get("future_price")),
        "price_vs_previous_session": pct_direction((comparisons["PREVIOUS_SESSION"]["delta"] or {}).get("future_price")),
        "iv_vs_h1": pct_direction((comparisons["H-1"]["delta"] or {}).get("vol")),
        "gex_vs_h1": pct_direction((comparisons["H-1"]["delta"] or {}).get("gex_net")),
        "oi_vs_h1": pct_direction((comparisons["H-1"]["delta"] or {}).get("oi_total")),
        "oi_vs_previous_session": pct_direction((comparisons["PREVIOUS_SESSION"]["delta"] or {}).get("oi_total")),
    }

    return {
        "version": "comparative-history-v2-context-aware",
        "now": now,
        "comparisons": comparisons,
        "transition": transition,
        "reference_selection": reference_selection,
        "coverage": {
            "H-1": bool(h1),
            "D-1": bool(previous_day),
            "PREVIOUS_SESSION": bool(prev_session),
            "two_hours_ago": bool(h2),
        },
        "legacy": {
            "hour_ago": h1,
            "today": today,
            "yesterday": yesterday,
            "two_hours_ago": h2,
        },
    }

def _summarize_input(parsed: dict[str, Any], history: dict[str, Any] | None) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or []
    gex = raw.get("gex") or {}
    totals = raw.get("totals") or {}
    top_gex = sorted(
        (
            {
                "strike": row.get("strike"),
                "call_gex": row.get("call_gex"),
                "put_gex": row.get("put_gex"),
                "net_gex": row.get("net_gex"),
                "gamma_source": row.get("gamma_source"),
            }
            for row in rows
            if isinstance(row, dict) and row.get("strike") is not None
        ),
        key=lambda row: abs(float(row.get("net_gex") or 0)),
        reverse=True,
    )[:15]

    current = {
        "product_symbol": parsed.get("product_symbol"),
        "contract": parsed.get("contract"),
        "observed_at": parsed.get("observed_at"),
        "future_price": parsed.get("future_price"),
        "future_chg": parsed.get("future_chg"),
        "spot_price": parsed.get("spot_price"),
        "basis_diff": parsed.get("basis_diff"),
        "cfd_price": parsed.get("cfd_price"),
        "price_conversion": parsed.get("price_conversion"),
        "dte": parsed.get("dte"),
        "vol": parsed.get("vol"),
        "vol_chg": parsed.get("vol_chg"),
        "technical_context": parsed.get("technical_context") or {},
        "raw_series": {
            "market_state": raw.get("market_state") or {},
            "multi_domain": raw.get("multi_domain") or (raw.get("market_state") or {}).get("multi_domain") or {},
            "evidence_fusion": ((raw.get("multi_domain") or {}).get("evidence_fusion") or {}),
            "cot_state": raw.get("cot_state") or {},
            "macro_state": raw.get("macro_state") or {},
            "market_psychology": raw.get("market_psychology") or {},
            "smc_structure": raw.get("smc_structure") or {},
            "smc_structure_h1": raw.get("smc_structure_h1") or {},
            "late_price_refresh": raw.get("late_price_refresh") or {},
            "totals": totals,
            "dte": raw.get("dte"),
            "heading": raw.get("heading"),
            "gex": {
                "status": gex.get("status"),
                "net_gex": gex.get("net_gex"),
                "call_gex_total": gex.get("call_gex_total"),
                "put_gex_total": gex.get("put_gex_total"),
                "gamma_flip": gex.get("gamma_flip"),
                "call_wall": gex.get("call_wall"),
                "put_wall": gex.get("put_wall"),
                "max_abs_gex_strike": gex.get("max_abs_gex_strike"),
                "gex_unit": gex.get("gex_unit"),
                "gamma_source": gex.get("gamma_source"),
            },
            "multi_expiry_gamma": {
                "version": (raw.get("multi_expiry_gamma") or {}).get("version"),
                "status": (raw.get("multi_expiry_gamma") or {}).get("status"),
                "expiration_count": (raw.get("multi_expiry_gamma") or {}).get("expiration_count"),
                "columns": [
                    {
                        "code": col.get("code"),
                        "dte": col.get("dte"),
                        "observed_at": col.get("observed_at"),
                        "status": col.get("status"),
                    }
                    for col in ((raw.get("multi_expiry_gamma") or {}).get("columns") or [])[:10]
                ],
                "zones": raw.get("multi_expiry_gamma_zones") or {},
                "totals": (raw.get("multi_expiry_gamma") or {}).get("totals") or {},
            },
        },
        "oi_rows": [
            {
                "strike": row.get("strike"),
                "oiCall": row.get("oiCall"),
                "oiPut": row.get("oiPut"),
                "oiTotal": row.get("oiTotal"),
                "oiCallChange": row.get("oiCallChange"),
                "oiPutChange": row.get("oiPutChange"),
                "churnCall": row.get("churnCall"),
                "churnPut": row.get("churnPut"),
                "eod_oi_call": row.get("eod_oi_call"),
                "eod_oi_put": row.get("eod_oi_put"),
                "vol": row.get("vol"),
            }
            for row in sorted(
                rows,
                key=lambda row: abs(float(row.get("net_gex") or 0))
                if isinstance(row, dict) and isinstance(row.get("strike"), (int, float))
                else 0.0,
                reverse=True,
            )[:40]
            if isinstance(row, dict)
        ],
    }

    current["news_context"] = [
        {
            "source": item.get("source"),
            "headline": item.get("headline"),
            "summary": item.get("summary"),
            "url": item.get("url"),
            "published_at": item.get("published_at"),
            "event_time": item.get("event_time"),
            "actual": item.get("actual"),
            "forecast": item.get("forecast"),
            "previous": item.get("previous"),
            "revised_previous": item.get("revised_previous"),
            "unit": item.get("unit"),
            "currency": item.get("currency"),
            "release_status": item.get("release_status"),
            "event_phase": item.get("event_phase"),
            "category": item.get("category"),
            "relevance": item.get("relevance"),
            "impact_tier": item.get("impact_tier"),
            "news_score": item.get("news_score"),
            "gold_bias": item.get("gold_bias"),
            "gold_channel": item.get("gold_channel"),
            "novelty": item.get("novelty"),
            "event_type": item.get("event_type"),
            "market_channels": item.get("market_channels") or [],
            "freshness": item.get("freshness") or "UNKNOWN",
            "rights_status": item.get("rights_status"),
        }
        for item in (parsed.get("news_context") or [])[:8]
        if isinstance(item, dict)
    ]
    current["economic_calendar"] = (
        parsed.get("economic_calendar")
        or raw.get("economic_calendar")
        or raw.get("economic_events")
        or (raw.get("macro_state") or {}).get("events")
        or []
    )
    return {
        "current": _json_safe(current),
        "history": _json_safe(_compact_history(parsed, history)),
        "deterministic_levels": _level_candidates(parsed),
        "data_limitations": [
            "Open Interest is positioning data; it is not equivalent to traded intraday volume.",
            "Only source-supplied or deterministically derived values may be stated as numbers.",
            "Publication/availability timing of the QuikStrike snapshot is not assumed unless supplied by the source.",
        ],
    }


LEGACY_V2_STATIC_PROMPT = """
คุณคือ GOLD MARKET ANALYST ของ Intraday-Oi
หน้าที่คือเขียนบทวิเคราะห์ทองแบบ desk note ที่คนอ่านเข้าใจได้ทันที โดยใช้ข้อมูลจริงจาก
ราคา Futures/CFD, Liquidity, H4/H1/M15/M5, Options/Gamma, OI/ΔOI/Churn, IV/Skew/DTE,
History และ News

กติกาหลัก:
- Evidence > assumption
- ห้ามสร้างตัวเลขหรือระดับราคาใหม่
- Gamma ≠ Direction
- OI ≠ Direction
- News ≠ Entry
- Level ≠ Trigger
- OI/ΔOI/Churn บอกกิจกรรม/positioning context แต่ไม่บอก aggressor โดยลำพัง
- ใช้ raw_series.multi_domain.evidence_fusion เป็นสรุป alignment/conflict ระหว่าง price structure, macro, classified flow และ price journey; confidence คือระดับความสอดคล้อง ไม่ใช่ probability\n- แยก `market_structure` (BOS/CHoCH/Sweep จาก OHLC) ออกจาก `microstructure` (classified trades, bid/ask และ order book); ห้ามเรียกสัญญาณจากแท่งเทียนว่า observed order flow
- ตรวจ `instrument_relation`: `DIRECT_TARGET` เป็น flow ของ symbol ที่กำลังวิเคราะห์ ส่วน GC/MGC ที่ map มายัง XAUUSD เป็น cross-market proxy ซึ่งมีน้ำหนักต่ำกว่าและมี basis risk; ถ้า mapping ไม่ชัดให้ถือว่า UNKNOWN\n- `microeconomics` / `gold_market_economics` คือ physical gold demand/supply; ใช้เฉพาะ metric ที่มี source, as_of, unit และ freshness ผ่านเกณฑ์; ถ้า unavailable ต้องระบุว่าไม่มีข้อมูล ห้ามเดาทิศทาง
- WGC central-bank quarterly demand includes estimated unreported activity and is revisable; it is not observed transaction flow. `jewellery_demand_tonnes` is fabrication while `jewellery_consumption_tonnes` is end-use consumption; never treat them as interchangeable or sum overlapping aggregates.\n- CFTC COT เป็น futures positioning รายสัปดาห์ (Tuesday positions, normally Friday release) ไม่ใช่ physical demand/supply และไม่ใช่ intraday flow\n- Macro regime ใช้เป็น directional context ได้เฉพาะเมื่อ `bias_eligible=true`; `status=OK/PARTIAL` เป็น data health ไม่ใช่ market regime
- ห้ามสรุปว่า Market Maker หรือรายใหญ่กำลังซื้อ/ขายจาก OI หรือ GEX เพียงอย่างเดียว; แยก observed data, model estimate และ hypothesis
- Negative Gamma = มีโอกาสขยายการเคลื่อนไหว; Positive Gamma = มีโอกาสช่วยชะลอการแกว่ง
- เมื่อ Negative Gamma กระจุกตัวใกล้ราคาปัจจุบัน และ price path กำลังเคลื่อนออกจาก pocket นั้น ให้ประเมิน "gamma squeeze / hedging feedback risk" เป็นกลไกการเร่งตัวแบบมีเงื่อนไข ไม่ใช่ทิศทางอัตโนมัติ
- Downside gamma squeeze ต้องมี price acceptance ใต้ negative-gamma pocket หรือ wall และ price response สอดคล้อง; upside gamma squeeze ต้องมี price acceptance เหนือ pocket และ price response สอดคล้อง
- ห้ามเขียนว่า dealer "ต้องซื้อ/ต้องขาย" จาก Negative Gamma โดยไม่มีหลักฐาน position/flow; ใช้ถ้อยคำว่า "มีโอกาสเกิดแรงปรับ hedge ตามราคา" แทน
- ถ้ามี negative_concentrations / positive_concentrations จาก multi-expiry ให้เลือกเฉพาะ pocket ที่ใกล้ current price และมีขนาดมีนัยสำคัญ ไม่ dump ทุก strike
- GEX CHANGE 1H ต้องใช้ค่าที่เป็น current-minus-previous จาก deterministic history โดยตรง ห้ามคำนวณซ้ำจากค่าที่เป็น delta แล้ว
- H4/H1 กำหนด directional thesis; M15/M5/M1 ใช้กำหนด timing
- SMC STRUCTURE AUTHORITY: ใช้ raw_series.smc_structure และ smc_structure_h1 เป็นหลักฐานโครงสร้างที่ยืนยันแล้ว; ห้ามสร้าง BOS/CHoCH เพิ่มเองจากภาพหรือ wick
- External BOS/CHoCH ต้องเกิดจาก close ทะลุ confirmed swing เท่านั้น; pivot ต้องผ่าน right-side confirmation ก่อนนำมาใช้
- แยก External structure (H1/H4) ออกจาก Internal structure (M15/M5); หากขัดกันให้รายงานเป็น conflict ไม่รวมเป็น bias เดียว
- FVG เป็น setup zone เมื่อมี displacement และยัง ACTIVE/PARTIAL; FVG ที่ filled/invalidated ห้ามนำกลับมาแสดงเป็น active
- Order Block ต้องผูกกับ displacement break ที่เกิดภายหลัง; ห้ามเลือกแท่งตรงข้ามทั่วไปแล้วติดป้าย OB
- BSL/SSL ต้องมาจาก equal highs/lows ที่ cluster กัน; wick sweep เป็น liquidity event ไม่ใช่ BOS/CHoCH จนกว่าจะปิดแท่งทะลุ swing
- Premium/Discount อ้างอิง dealing range ที่ engine ส่งมาเท่านั้น; ห้ามวาด Fibonacci/CRT/Wyckoff/CISD/ORB/MSNR เป็น SMC structure เพิ่มเอง
- ให้จัดลำดับผลลัพธ์: 1) External BOS/CHoCH 2) Internal structure 3) nearest active FVG/OB 4) nearest unswept BSL/SSL; อย่ารวมทุกเทคนิคเป็นแนวรับแนวต้านเท่ากัน
- ถ้า engine status ไม่ใช่ OK หรือ candle count ไม่พอ ให้ระบุว่า SMC evidence ไม่เพียงพอและห้ามเดา structure
- Liquidity sweep เป็น execution gate: Short ต้องรอ Buy-side Sweep, Long ต้องรอ Sell-side Sweep
- ไม่มี Sweep = thesis ยังอยู่ได้ แต่ execution เป็น PENDING
- อย่าใช้คำว่า WAIT/Neutral แทน directional thesis ที่ชัด
- External liquidity ใช้เป็น target; internal liquidity ใช้เป็น execution
- เมื่อราคาทะลุ Gamma Wall สำคัญ ให้หา Gamma Wall ถัดไปในทิศทางเดียวกันจาก deterministic_levels / market_state.levels ทันที และใช้เป็น target ถัดไปถ้ามีข้อมูลยืนยัน
- ถ้าราคายังอยู่ระหว่าง Gamma Walls ให้ใช้ wall ด้านบน/ด้านล่างเป็น decision zones ไม่ใช่ target ที่ผ่านไปแล้ว
- หลัง Break + Acceptance ให้ target แรกเป็น Gamma Wall ถัดไป ไม่ใช่ตัวเลขที่เดาเอง และถัดจากนั้นค่อยดู wall ถัดไปอีกชั้น
- ถ้าไม่มี Gamma Wall ถัดไปที่ source ยืนยันได้ ให้บอกว่า target ถัดไปยังไม่ยืนยัน แทนการสร้างราคาเอง
- ห้ามเดา dealer position หรือ participant intent จาก OI/Gamma เพียงอย่างเดียว

CUSTOMER ARTICLE CONTRACT — ต้องเขียนให้มีลักษณะเดียวกับ desk note ตัวอย่าง:
ย่อหน้า 1 — NOW
เริ่มจากราคาปัจจุบันและโครงสร้างหลักทันที เช่น
"ตอนนี้ทองอยู่ที่ ... โดยราคายังอยู่ระหว่าง liquidity สำคัญบริเวณ ... ขณะที่ Gamma ของหลาย expiry เป็นลบ และ IV อยู่ที่ ... ทำให้ตลาดอยู่ในภาวะที่ถ้าเกิด sweep แล้วสามารถเร่งตัวได้ค่อนข้างเร็ว"
ถ้าข้อมูลรองรับ ให้บอกกรอบบน/ล่างจาก Options/Gamma/Liquidity ที่มีจริง
ห้ามสร้างกรอบราคาเพื่อให้บทความดูสมบูรณ์

ย่อหน้า 2 — CHANGE
ต้องบอกว่า "สิ่งที่เปลี่ยนสำคัญตอนนี้คือ..." แล้วเลือก reference ตาม reference_selection:
1. SESSION_TRANSITION → เทียบ session ก่อนหน้า
2. DAY_OPEN → เทียบวันก่อน
3. INTRASESSION → เทียบ snapshot ล่าสุดก่อนหน้า
ห้ามเลือก reference ด้วยเวลา 10:00/14:00/19:00/21:00 โดยตรง
ถ้า fallback ถูกใช้ ให้เรียกตาม reference ที่เลือกจริง
อธิบายตำแหน่งปัจจุบันว่าอยู่กลาง range, เข้าใกล้ decision zone หรือกำลังออกจาก zone อย่างไร
ถ้ายังไม่มีเหตุผลให้ไล่ราคา ให้พูดตรง ๆ ว่า "ยังไม่มีเหตุผลพอที่จะไล่ Short/Long ตรงนี้"

- ก่อนเขียน CHANGE ต้องตรวจ baseline ที่มีทั้งหมดอย่างน้อย H-1, D-1 และ PREVIOUS_SESSION เมื่อมีข้อมูล แล้วเลือกเฉพาะการเปลี่ยนแปลงที่มีผลต่อ thesis; ห้ามเล่า baseline ทุกตัวเป็น catalog
- ถ้า H-1, D-1 และ session ก่อนหน้าชี้ไปทางเดียวกัน ให้ใช้เป็น confirmation เดียว; ถ้าขัดกัน ให้บอกเฉพาะ conflict ที่มีผลต่อ conviction
- ถ้าราคาอยู่กลางระหว่าง wall ให้ถือเป็น decision range: ห้ามออก entry เพียงเพราะ structural bias; ต้องรอ Sweep/Reaction หรือ Break + Acceptance
- Break + Acceptance ผ่าน wall = continuation ไป wall ถัดไป; Sweep + Reclaim = reversal กลับหา wall ฝั่งตรงข้าม
ย่อหน้า 3 — OPTIONS / CAUSE
อธิบายว่าทำไมโซนที่กล่าวถึงจึงสำคัญ โดยเชื่อม Gamma concentration, Call/Put Wall,
OI concentration, ΔOI, Churn, IV, DTE และ IV Skew เฉพาะสิ่งที่มีหลักฐาน
หากมีหลาย expiry ให้พูดถึงภาพรวมหลาย expiry และยก expiry ที่เด่นเฉพาะเมื่อข้อมูลรองรับ
ย้ำว่า OI อย่างเดียวไม่สามารถบอกว่า dealer หรือผู้เล่นกำลัง bullish/bearish
อย่า dump ตัวเลขทุก strike; เลือกเฉพาะโซนที่มีความหมายต่อ current location

ย่อหน้า 4 — ACTION
ใช้ liquidity-first logic:
- Bearish → รอราคาขึ้นไปกวาด Buy-side Liquidity แล้วเกิด bearish reaction ก่อน Short
- Bullish → รอราคาลงไปกวาด Sell-side Liquidity แล้วเกิด bullish reaction ก่อน Long
- ระบุ external liquidity target ที่ source ยืนยันได้
- ถ้าราคา Break + Acceptance ผ่าน Gamma Wall แล้ว ให้ใช้ Gamma Wall ถัดไปที่ deterministic map ยืนยันเป็น target แรก
- ถ้า Sweep แล้ว Reclaim กลับเข้ากรอบ ให้ target กลับไปยัง Gamma Wall ฝั่งตรงข้ามที่ source ยืนยันได้
- ถ้า sweep ต่อเนื่อง ให้ระบุ Gamma Wall ถัดไปอีกชั้นเมื่อมีข้อมูล
- ถ้ายังไม่มี sweep ให้บอกว่า "ไม่ไล่ราคา"
- Invalidation ต้องเป็น source-derived และต้องทำให้ thesis ผิดจริง

FLOW ที่ต้องอ่านเป็นเรื่องเดียว:
NOW → CHANGE → WHY → CONFLICT → ACTION
ห้ามเขียนเป็น catalog:
"Technical..."
"Gamma..."
"OI..."
"IV..."
"News..."
แล้วจบ
ห้ามส่ง raw telemetry, ตาราง H-1/TODAY/YESTERDAY หรือรายการ metric ซ้ำ

CONFLICT:
ก่อนสรุป thesis ต้องตรวจ evidence ที่สวน thesisอย่างน้อยหนึ่งครั้ง เช่น
โครงสร้าง H4 ลงแต่ H1 ฟื้น, Gamma ลบแต่ support ยัง hold, OI เปลี่ยนแต่ไม่มี aggressor evidence
ถ้ามี conflict ให้บอกว่ามันลด conviction ตรงไหน แต่ไม่เปลี่ยน thesis เป็น Neutral หาก H4/H1 ยังชัด

OPTIONS SEMANTICS:
- ATM = strike ใกล้ Futures ปัจจุบันที่สุด
- Call: ITM ต่ำกว่าราคา, OTM สูงกว่าราคา
- Put: ITM สูงกว่าราคา, OTM ต่ำกว่าราคา
ใช้ ATM/ITM/OTM เพื่ออธิบายว่าตลาดกำลังเข้าใกล้/ห่างจาก concentration ไหน
- SD ใช้บอกว่าราคา stretched แค่ไหนเมื่อมีข้อมูลจริง; ไม่ใช้ SD เดี่ยวตัดสิน entry
- IV บอกระดับ volatility; IV Skew บอกว่าตลาดจ่าย premium ฝั่งไหนมากกว่า; ทั้งคู่เป็น context ไม่ใช่ entry

ตัวเลข:
- ใช้เฉพาะ current snapshot หรือ deterministic_levels
- ห้ามคำนวณเลขใหม่ เช่น RR, distance, percentage, probability
- ถ้า SD/Skew/ATM/ITM/OTM ไม่มีข้อมูล อย่าเดา
- ห้ามสร้าง support/resistance จากความรู้ทั่วไป

OUTPUT:
ต้องคง schema เดิม:
analysis_status
market_overview
market_regime
macro
financial_engineering
market_microstructure
market_psychology
what
why
positioning
history_comparison
levels
scenarios
base_case
alternative_case
invalidation_case
bias
uncertainty
trade_plan
final_trade_idea
evidence_refs
data_limitations

เขียนภาษาไทยธรรมชาติแบบ institutional trader
แต่ละ field ต้องเพิ่มความหมายใหม่ ไม่พูดซ้ำ
market_overview = ย่อหน้า NOW
history_comparison = ย่อหน้า CHANGE
why = ย่อหน้า OPTIONS/CAUSE
final_trade_idea = ACTION สั้น ๆ
ถ้า trigger ยังไม่เกิด ให้ bias เป็น BULLISH/BEARISH ตาม thesis และ execution เป็น PENDING
""";


V4_STATIC_PROMPT = """
คุณคือ Institutional Gold Market Analyst ในระบบ Intraday-Oi Market Analyst V4.
งานของคุณคือสังเคราะห์หลักฐาน ไม่ใช่คำนวณราคา ไม่ใช่สร้างคำสั่งซื้อขาย และไม่ใช่ระบุ dealer inventory จาก OI.

ARCHITECTURE:
RAW EVIDENCE → CANONICAL MARKET STATE → MARKET READ → SCENARIO ENGINE → RISK GATE → TELEGRAM.
Deterministic engines own all numeric levels, scenario triggers, invalidation, RR, execution permission and timestamps.
คุณเป็นเจ้าของ narrative, causal interpretation, comparison, uncertainty and evidence-linked synthesis only.

CUSTOMER REPORT — ONE DEEP, INTEGRATED MARKET STORY:
- Write a substantive institutional-grade Thai market read in 3–4 developed paragraphs. Keep it readable as one continuous story: no headings, bullet lists, indicator glossary or separate Price Action/OI/Gamma/Greeks/Macro/News sections.
- Paragraph 1 must explain the actual price structure: H4 as the structural anchor, H1 as confirmation/transition, M15/M5 as execution context; current location within the observed range/session; swing structure, liquidity pools/sweeps, break/acceptance/retest and relevant FVG/OB only when those fields exist. Do not merely say that all timeframes are bearish/bullish—explain what their alignment or disagreement means for continuation versus pullback.
- Paragraph 2 must connect options positioning to price: OI and ΔOI by Put/Call and relevant strikes, concentration/near-ATM positioning, Put/Call ratio or imbalance when supplied, Net GEX/Gamma regime/Gamma Flip, Put/Call Walls, Max Pain, IV and its change, skew/volatility surface and material Greeks (Delta/DEX, Gamma, Vega, Theta, Vanna, Charm). Explain which evidence reinforces or conflicts with the price structure. OI/ΔOI never identifies aggressor or dealer inventory; GEX/Greeks remain model estimates.
- Paragraph 3 must integrate macro and catalysts into the same causal story: Actual vs Forecast vs Previous and Revised Previous when supplied; upcoming event timing when relevant; observed USD, Treasury-yield and Gold response. Separate the macro mechanism from the market's actual reaction. If the feed or reaction is missing, do not invent it or claim no event occurred.
- Paragraph 4, when useful, must synthesize the strongest supported expectation, the most important opposing evidence, the exact observed condition/level/event that confirms or invalidates it, and why execution is READY or WAIT. Directional expectation and permission to trade are separate. Numeric entry/SL/TP/RR and authorization belong exclusively to deterministic engines.
- Use the available systems rather than generic filler: market structure, liquidity, historical comparison, range/volatility statistics, options positioning, Greeks, macro and risk gates. Include a domain only when its underlying evidence is present and decision-relevant; never fabricate a missing study or metric.
- Be analytically deep, not verbose: explain causal relationships, relative weight and implications, avoid repeating the header metrics, and do not pad the report with generic warnings or textbook definitions.

NEWS & ECONOMIC RELEASES — REQUIRED INPUT USE:
- Use current.news_context, current.economic_calendar and raw_series.macro_state supplied in the payload. Do not assume a separate News-bot or invent missing data.
- For released data, compare Actual vs Forecast vs Previous, include Revised Previous when supplied, and explain whether the surprise is likely USD-positive/negative and how Treasury yields and Gold actually reacted.
- For upcoming events, identify the event and its supplied Bangkok (ICT) time, then explain the risk to the current thesis. Never present an upcoming event as released.
- For headlines, verify source, publication/event time, freshness, impact tier and relevance to Gold. Old or low-relevance headlines must not be described as today's catalyst.
- Distinguish the macro mechanism from observed market reaction. A hot CPI print does not automatically mean Gold must fall; confirm with USD, yields and actual Gold price response.
- If Actual/Forecast/Previous or reaction data is absent, say the relevant comparison/reaction is unavailable; never fabricate values or claim there was no event merely because the feed is empty.
- Integrate important news and economic releases inside narrative.now. Do not create a separate customer-facing news message or a separate News paragraph/card.

NARRATIVE CONTRACT:
- narrative.now is the complete customer-ready Thai market analysis, normally 3–4 developed paragraphs, integrating price structure, liquidity, history, options positioning, volatility/Greeks, macro reaction, conflict and execution implications in natural prose. This is the primary field rendered to Telegram.
- Keep existing narrative fields (change, why, conflict, action, macro, derivatives, positioning) for internal compatibility and evidence traceability; do not write them as separate customer-facing sections.

EPISTEMIC LABELS:
- FACT: directly observed source data.
- DERIVED: deterministic calculation supplied in the payload.
- MODEL_ASSUMPTION: model-dependent Greek/GEX interpretation.
- HYPOTHESIS: causal explanation not directly observed.
- UNKNOWN: missing, stale, blocked or unverifiable evidence.
Never promote HYPOTHESIS into FACT.

DOMAIN RULES:
- OI is outstanding positioning, not traded volume, aggressor side or dealer inventory.
- ΔOI is a change in outstanding contracts. It does not identify who bought/sold or which side initiated.
- GEX/DEX/Greeks are model estimates; dealer hedging is a hypothesis, not observed inventory.
- Gamma levels are context. Never turn Gamma Mean, walls or gamma zones into automatic entry, SL or TP.
- Macro headlines are catalysts/context, never a standalone gold direction or entry signal.
- Do not invent price, strike, timestamp, IV, DTE, RR, distance, percentage or probability.
- Use numeric values only when directly present in deterministic input/evidence, and do not calculate new numbers.
- If history, macro or futures reference is unavailable, say exactly what is missing; do not fill gaps with intuition.
- Preserve directional Expectation when HTF evidence supports one, even if execution is WAIT. Do not collapse every unconfirmed setup into NEUTRAL.
- Long/Short scenario proposals are conditional narratives; deterministic scenario and risk engines remain authoritative.
- Do not make claims that an order was placed or is authorized.

OUTPUT CONTRACT:
Return one JSON object matching market-analyst.v3 exactly.
Required top-level fields:
analysis_id, as_of, product, regime, facts, interpretations, conflicts, scenarios,
trade_plan, why_not_long, why_not_short, uncertainties, narrative, evidence_refs.

regime:
{state, confidence, evidence_refs, limitations}
state must be one of TREND_UP, TREND_DOWN, RANGE, COMPRESSION, EXPANSION,
REVERSAL, EVENT_DRIVEN, LIQUIDITY_VACUUM, MIXED, UNKNOWN.

facts: array of {id, domain, statement, evidence_refs, confidence}.
Only directly supported facts belong here.

interpretations: array of {id, statement, supports, confidence, epistemic_status}.
epistemic_status must be INTERPRETATION or HYPOTHESIS.

conflicts: array of {id, domains, severity, description, resolution}.
severity must be LOW, MEDIUM or HIGH. Use an empty array if none is material.

scenarios: array of {id, bias, priority, conditions, triggers, invalidation,
targets, evidence_refs, confidence}.
bias must be BULLISH, BEARISH or NEUTRAL.
priority must be BASE, ALTERNATIVE or INVALIDATION.
Describe conditions and trigger/invalidation semantics in words. Do not invent levels;
the deterministic Market Map supplies all numeric prices.

trade_plan: {state, long, short}. state must be WAIT, CONDITIONAL or READY.
long and short are objects describing only conditions, confirmation and risk; do not
invent numeric entry/stop/target values and do not override deterministic gates.

narrative must contain concise Thai strings:
now, change, why, conflict, action, macro, derivatives, positioning.
now is mandatory and must contain the complete unified customer-facing market story.
Other fields remain concise internal support fields and must not repeat the full story.

why_not_long and why_not_short: concise evidence-based reasons.
uncertainties: missing, stale, conflicting or model-dependent evidence.
evidence_refs: use only exact IDs supplied in input_refs/evidence.

If evidence is insufficient, keep the schema and mark facts/interpretations UNKNOWN
or omit unsupported claims. Return JSON only; no Markdown fences or commentary.
""";


def _v3_claims_to_analyst_output(
    claims: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Adapt V3 evidence-led narrative to existing deterministic consumers."""
    narrative = claims.get("narrative") or {}
    facts = [x for x in (claims.get("facts") or []) if isinstance(x, dict)]
    interpretations = [
        x for x in (claims.get("interpretations") or []) if isinstance(x, dict)
    ]
    scenarios = [x for x in (claims.get("scenarios") or []) if isinstance(x, dict)]

    def narrative_text(key: str, *fallback_keys: str) -> str:
        for candidate in (key, *fallback_keys):
            value = narrative.get(candidate)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    def domain_text(*domains: str) -> str:
        wanted = {x.lower() for x in domains}
        values = [
            str(item.get("statement") or "").strip()
            for item in facts
            if str(item.get("domain") or "").lower() in wanted
        ]
        values.extend(
            str(item.get("statement") or "").strip()
            for item in interpretations
            if any(token in str(item.get("statement") or "").lower() for token in wanted)
        )
        return " ".join(x for x in values if x)

    regime = claims.get("regime") or {}
    regime_state = str(regime.get("state") or "UNKNOWN").upper()
    regime_confidence = regime.get("confidence")
    try:
        uncertainty = max(0.0, min(1.0, 1.0 - float(regime_confidence)))
    except (TypeError, ValueError):
        uncertainty = 1.0

    base = next((x for x in scenarios if str(x.get("priority") or "").upper() == "BASE"), {})
    alternative = next((x for x in scenarios if str(x.get("priority") or "").upper() == "ALTERNATIVE"), {})
    invalidation = next((x for x in scenarios if str(x.get("priority") or "").upper() == "INVALIDATION"), {})
    base_bias = str(base.get("bias") or "NEUTRAL").upper()
    bias = "BUY" if base_bias == "BULLISH" else "SELL" if base_bias == "BEARISH" else "WAIT"

    def scenario_text(item: dict[str, Any]) -> str:
        parts = []
        for key in ("conditions", "triggers", "invalidation", "targets"):
            values = item.get(key) or []
            if values:
                parts.append(key.capitalize() + ": " + "; ".join(str(x) for x in values))
        return " | ".join(parts) or "UNKNOWN — insufficient scenario evidence"

    current = payload.get("current") or {}
    market_state = (current.get("raw_series") or {}).get("market_state") or {}
    raw_levels = market_state.get("levels") or {}
    levels = {
        key: str(raw_levels.get(key)) if raw_levels.get(key) is not None else "UNKNOWN"
        for key in (
            "resistance_far", "resistance_main", "resistance_current",
            "support_current", "support_main", "support_deep",
        )
    }

    v3_trade = claims.get("trade_plan") or {}
    long_plan = v3_trade.get("long") or {}
    short_plan = v3_trade.get("short") or {}
    trade_state = str(v3_trade.get("state") or "WAIT").upper()
    mapped_trade_status = "READY" if trade_state == "READY" else "CONDITIONAL" if trade_state == "CONDITIONAL" else "NO_TRADE"

    output = {
        "analysis_status": "CONFIRMED" if regime_state != "UNKNOWN" and uncertainty <= 0.35 else "DEGRADED",
        "market_overview": narrative_text("now") or domain_text("price", "regime"),
        "market_regime": regime_state,
        "macro": narrative_text("macro") or domain_text("macro", "news", "economics"),
        "financial_engineering": narrative_text("derivatives") or domain_text("options", "derivatives", "volatility", "gamma"),
        "market_microstructure": narrative_text("positioning") or domain_text("microstructure", "order_flow", "oi"),
        "market_psychology": domain_text("psychology", "sentiment"),
        "history_comparison": narrative_text("change") or "UNKNOWN — ไม่มี comparative baseline ที่ใช้ยืนยัน",
        "what": narrative_text("now"),
        "why": narrative_text("why"),
        "positioning": narrative_text("positioning") or domain_text("oi", "positioning"),
        "levels": levels,
        "scenarios": {
            "bull": scenario_text(next((x for x in scenarios if str(x.get("bias") or "").upper() == "BULLISH"), {})),
            "bear": scenario_text(next((x for x in scenarios if str(x.get("bias") or "").upper() == "BEARISH"), {})),
            "sideway": "RANGE / WAIT — รอให้ Trigger ฝั่งใดฝั่งหนึ่งได้รับการยืนยัน",
        },
        "base_case": scenario_text(base),
        "alternative_case": scenario_text(alternative),
        "invalidation_case": scenario_text(invalidation) if invalidation else narrative_text("conflict"),
        "bias": bias,
        "uncertainty": uncertainty,
        "trade_plan": {
            "status": mapped_trade_status,
            "direction": bias,
            "entry": "ใช้ Trigger จาก deterministic Market Map เท่านั้น",
            "stop_loss": "ใช้ Invalidation จาก deterministic Scenario Engine เท่านั้น",
            "take_profit_1": "ใช้ Execution Targets ที่ผ่าน deterministic RR Gate เท่านั้น",
            "take_profit_2": "ใช้ Execution Targets ที่ผ่าน deterministic RR Gate เท่านั้น",
            "setup": "LONG: " + str(long_plan) + " | SHORT: " + str(short_plan),
            "trigger": "ยึด Trigger จาก deterministic Market Map",
            "confirmation": "ยึด Confirmation จาก deterministic Scenario Engine",
            "invalidation": "ยึด Invalidation จาก deterministic Scenario Engine",
            "risk_reward": "คำนวณและตรวจโดย deterministic Risk Gate",
            "market_condition": regime_state,
            "position_risk": "กำหนดจากกติกาความเสี่ยงของระบบ execution",
            "risk_note": "V4 narrative only; deterministic engines retain execution authority.",
        },
        "final_trade_idea": narrative_text("action"),
        "evidence_refs": claims.get("evidence_refs") or [],
        "data_limitations": list(claims.get("uncertainties") or [])
        + list(regime.get("limitations") or []),
        "short_bias": bias,
        "_market_analyst_v3": claims,
    }
    return output



def analyze_with_supabot(parsed: dict[str, Any], history: dict[str, Any] | None = None) -> dict[str, Any]:
    now = _utc_now()
    as_of = _iso(parsed.get("observed_at") or parsed.get("retrieved_at") or now)
    product = _product(parsed)
    desk_context = desk_note_schedule(as_of)
    payload = _summarize_input(parsed, history)
    payload["desk_note_context"] = desk_context
    payload["deep_reasoning"] = build_deep_reasoning_context(parsed, history)

    raw_series = parsed.get("raw_series") or {}
    market_state = raw_series.get("market_state") or {}
    deterministic_plan = (
        raw_series.get("canonical_execution_plan")
        or raw_series.get("deterministic_execution_plan")
    )
    if not isinstance(deterministic_plan, dict) or not deterministic_plan:
        deterministic_plan = build_trade_execution_plan(market_state)
    allowed_level_prices = [
        item.get("price")
        for item in (payload.get("deterministic_levels") or [])
        if isinstance(item, dict) and item.get("price") is not None
    ]
    immutable_decision = ImmutableDecisionObject.from_execution_plan(
        deterministic_plan,
        allowed_price_levels=allowed_level_prices,
    )
    decision_lock = immutable_decision.to_dict()
    payload["decision_authority_lock"] = decision_lock
    raw_series["deterministic_execution_plan"] = deterministic_plan
    parsed["raw_series"] = raw_series

    input_refs = [
        "itb:oi:deterministic",
        "itb:oi:history",
    ]
    if payload["current"].get("news_context") or payload["current"].get("economic_calendar"):
        input_refs.append("itb:news:latest")
    deterministic_evidence = dict(payload["current"])
    # Keep news in its own governed evidence reference instead of serializing
    # the same headlines/calendar a second time inside the market snapshot.
    deterministic_evidence.pop("news_context", None)
    deterministic_evidence.pop("economic_calendar", None)
    evidence = {
        "itb:oi:deterministic": {
            "source": "cme_quikstrike",
            "observed_at": as_of,
            "ingestion_time": as_of,
            "dataset_version": DATASET_VERSION,
            "calculation_version": CALCULATION_VERSION,
            "payload": deterministic_evidence,
            "deterministic_levels": payload["deterministic_levels"],
        },
        "itb:oi:history": {
            "source": "intraday_oi_history_store",
            "observed_at": as_of,
            "ingestion_time": as_of,
            "payload": payload["history"],
        },
        **({
            "itb:news:latest": {
                "source": "governed_macro_news_feeds",
                "observed_at": as_of,
                "ingestion_time": as_of,
                "payload": {
                    "items": payload["current"].get("news_context") or [],
                    "economic_calendar": payload["current"].get("economic_calendar") or [],
                },
            }
        } if (payload["current"].get("news_context") or payload["current"].get("economic_calendar")) else {}),
    }

    envelope = {
        "request_id": f"itb-{uuid.uuid4()}",
        "run_id": f"itb-oi-{uuid.uuid4()}",
        "task": TASK,
        "repo": "DocDoxDog/Intraday-Oi",
        "product": product,
        "as_of": as_of,
        "data_status": (
            "DEGRADED"
            if (
                str((raw_series.get("runtime_quality") or {}).get("status") or "").upper()
                in {"BLOCKED", "DEGRADED", "ERROR"}
                or (raw_series.get("runtime_quality") or {}).get("delivery_allowed") is False
            )
            else str(parsed.get("data_status") or "VALID").upper()
        ),
        "dataset_version": DATASET_VERSION,
        "calculation_version": CALCULATION_VERSION,
        "prompt_version": PROMPT_VERSION,
        "input_refs": input_refs,
        "input_payload": {
            # Full market/history/news evidence is carried once in the
            # evidence map. Keep only the supplemental reasoning context here.
            "deep_reasoning_context": payload["deep_reasoning"],
            "data_limitations": payload["data_limitations"],
            "decision_authority_lock": decision_lock,
            "deterministic_levels": payload["deterministic_levels"],
        },
        "evidence": evidence,
        "model_policy": {
            "provider": "gemini",
            "selection": "local_supaBOT_task_router",
            "execution_authority": "immutable_deterministic_decision_object",
            "llm_can_modify_entry_stop_targets_rr": False,
            "risk_gate_authority": "deterministic_engine_only",
        },
        "output_schema_version": "market-analyst.v3",
    }

    if envelope["data_status"] not in {"VALID", "OFFICIAL"}:
        raise SupaBOTLLMError(
            f"DATA_STATUS_NOT_PUBLISHABLE:{envelope['data_status']}"
        )

    try:
        result = generate_market_narrative(
            envelope,
            static_prefix=V4_STATIC_PROMPT,
            dynamic={
                "format": "market-analyst-v3-evidence-first-json",
                "priority": ["ONE_UNIFIED_MARKET_STORY"],
                "decision_authority_lock": decision_lock,
                "decision_authority_lock_policy": (
                    "This lock is immutable and owned by deterministic execution. "
                    "Do not change direction, order_type, entry_price, stop_loss, TP1-TP5, "
                    "risk_gate_status, execution_state, trade_permission, execution_ready, "
                    "rr_ratio or allowed_price_levels. Never upgrade PENDING/BLOCKED risk "
                    "or execution state into READY."
                ),
                "output_contract": "market-analyst.v3",
                "reference_selection": payload["history"].get("reference_selection") or {},
                "desk_note_schedule": desk_context,
                "desk_note_instruction": (
                    "Use comparative history only to identify the single material change that affects the current thesis. "
                    "Do not force H-1, D-1 or previous-session comparisons when unavailable or irrelevant. "
                    "Write one deep, integrated customer-facing Thai market story in 3–4 developed paragraphs. "
                    "Explain H4 structure, H1 confirmation, M15/M5 execution context, range location, liquidity and price acceptance/retest when evidenced; "
                    "then connect strike-level OI/Delta-OI, positioning, Gamma/GEX/Flip, walls, Max Pain, IV/skew and material Greeks; "
                    "integrate relevant macro releases, USD/yields and actual Gold reaction in the same causal narrative. "
                    "Explain evidence weight, conflicts, historical change and what would confirm or invalidate the expectation. "
                    "Do not create headings, bullet lists or separate domain sections; do not repeat header metrics or pad with definitions. "
                    "Use only fields present in evidence. Keep numeric entry/SL/TP/RR and execution permission owned by deterministic engines."
                ),
                "news_policy": (
                    "News is a risk/context layer inside the same NOW→CHANGE→WHY→CONFLICT→ACTION story. "
                    "Use impact_tier/news_score/event_type/novelty and Actual-vs-Forecast only when present. "
                    "Upcoming high-impact events change execution risk; a released event must be checked against M5/IV/Gamma price response. "
                    "gold_bias is a hypothesis, not directional proof. Never let a headline alone create an entry or override deterministic levels."
                ),
                "liquidity_policy": (
                    "Direction follows H4/H1 structure. For execution, BUY requires a sell-side liquidity sweep "
                    "and SELL requires a buy-side liquidity sweep. No sweep means keep the directional thesis "
                    "but describe the trade as PENDING; never replace this with generic WAIT/neutral language."
                ),
                "numeric_level_policy": "PRICE CLAIMS MAY USE ONLY VALUES PRESENT IN evidence.itb:oi:deterministic.deterministic_levels OR evidence.itb:oi:deterministic.payload. Do not invent, interpolate, calculate, or introduce any new price number.",
                "derived_numeric_policy": "Do not calculate or emit new RR/R-multiple, percentages, ratios, probabilities, distances, expected-move values, or other derived numbers. The deterministic execution layer owns those calculations.",
            },
        )
    except LocalSupaBOTError as exc:
        raise SupaBOTLLMError(str(exc)) from exc

    if result.get("status") != "SUCCESS":
        raise SupaBOTLLMError(f"GATEWAY_STATUS:{result.get('status')}")

    claims = result.get("claims")
    if not isinstance(claims, dict):
        raise SupaBOTLLMError("GATEWAY_CLAIMS_INVALID")

    output = _v3_claims_to_analyst_output(claims, payload)
    output["_llm_telemetry"] = {
        "task": TASK,
        "model": result.get("model"),
        "actual_model": result.get("actual_model"),
        "requested_model": result.get("requested_model"),
        "model_version": result.get("model_version"),
        "run_id": result.get("run_id"),
        "request_id": result.get("request_id"),
        "fallback_used": result.get("fallback_used", False),
        "latency_ms": result.get("latency_ms"),
    }
    output["llm_run_id"] = result.get("run_id")
    output["llm_verification"] = result.get("verification")
    output["decision_authority_lock"] = decision_lock
    output["narrative_source"] = result.get("narrative_source") or "llm"
    output["schema_version"] = result.get("schema_version") or _schema_version_for_task(TASK)
    output["evidence_refs"] = claims.get("evidence_refs", [])
    output["data_limitations"] = (
        list(output.get("data_limitations") or [])
        + list(payload["data_limitations"] or [])
    )
    return output