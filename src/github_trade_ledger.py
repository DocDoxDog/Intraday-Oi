"""Persist active-order and closed-trade state into repository ledgers.

The live workflow runs inside a checked-out Git repository. This module only
writes deterministic JSON/JSONL/Markdown files; the workflow performs the Git
commit with [skip ci] after the live pipeline finishes.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ACTIVE_PATH = Path("data/journal/active_order.json")
HISTORY_PATH = Path("data/journal/trade_history.jsonl")
REPORT_PATH = Path("REPORTS/TRADE_PERFORMANCE.md")


def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _read_history() -> list[dict[str, Any]]:
    if not HISTORY_PATH.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in HISTORY_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_json_safe(payload), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )




def _duration_minutes(start_value: Any, end_value: Any) -> float | None:
    def parse(value: Any) -> datetime | None:
        if value is None:
            return None
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except (TypeError, ValueError):
            return None

    start = parse(start_value)
    end = parse(end_value)
    if start is None or end is None:
        return None
    return round(max(0.0, (end - start).total_seconds() / 60.0), 2)


def _performance(history: list[dict[str, Any]]) -> dict[str, Any]:
    closed = [row for row in history if str(row.get("outcome") or "").upper() in {"WIN", "LOSS", "BE", "EXPIRED"}]
    wins = sum(1 for row in closed if str(row.get("outcome") or "").upper() == "WIN")
    losses = sum(1 for row in closed if str(row.get("outcome") or "").upper() == "LOSS")
    be = sum(1 for row in closed if str(row.get("outcome") or "").upper() == "BE")
    realized = [_num(row.get("realized_r")) for row in closed]
    realized = [x for x in realized if x is not None]
    mfes = [_num(row.get("mfe_r")) for row in closed]
    maes = [_num(row.get("mae_r")) for row in closed]
    mfes = [x for x in mfes if x is not None]
    maes = [x for x in maes if x is not None]
    total = len(closed)
    gross_profit = sum(x for x in realized if x > 0)
    gross_loss = abs(sum(x for x in realized if x < 0))
    by_order: dict[str, dict[str, Any]] = {}
    by_regime: dict[str, dict[str, Any]] = {}
    for row in closed:
        for key, group in (("order_type", row.get("order_type") or "UNKNOWN"), ("vanna_regime", row.get("vanna_regime") or "UNKNOWN")):
            target = by_order if key == "order_type" else by_regime
            bucket = str(group)
            item = target.setdefault(bucket, {"trades": 0, "wins": 0, "net_r": 0.0})
            item["trades"] += 1
            item["wins"] += int(str(row.get("outcome") or "").upper() == "WIN")
            item["net_r"] += _num(row.get("realized_r")) or 0.0
    return {
        "total_trades": total,
        "win_rate": round((wins / max(wins + losses, 1)) * 100.0, 2),
        "wins": wins,
        "losses": losses,
        "breakeven": be,
        "net_r": round(sum(realized), 4),
        "profit_factor": round(gross_profit / gross_loss, 3) if gross_loss > 0 else None,
        "avg_mfe_r": round(sum(mfes) / len(mfes), 4) if mfes else None,
        "avg_mae_r": round(sum(maes) / len(maes), 4) if maes else None,
        "by_order_type": by_order,
        "by_vanna_regime": by_regime,
    }


def _write_report(history: list[dict[str, Any]]) -> None:
    stats = _performance(history)
    lines = [
        "# Trade Performance",
        "",
        f"- Total Trades: {stats['total_trades']}",
        f"- Win Rate: {stats['win_rate']:.2f}%",
        f"- Net R: {stats['net_r']:+.2f}R",
        f"- Profit Factor: {stats['profit_factor'] if stats['profit_factor'] is not None else 'n/a'}",
        f"- Average MFE: {stats['avg_mfe_r'] if stats['avg_mfe_r'] is not None else 'n/a'}R",
        f"- Average MAE: {stats['avg_mae_r'] if stats['avg_mae_r'] is not None else 'n/a'}R",
        "",
        "## By Order Type",
        "",
        "| Order Type | Trades | Wins | Win Rate | Net R |",
        "|---|---:|---:|---:|---:|",
    ]
    for key, item in sorted(stats["by_order_type"].items()):
        wr = (item["wins"] / item["trades"] * 100.0) if item["trades"] else 0.0
        lines.append(f"| {key} | {item['trades']} | {item['wins']} | {wr:.1f}% | {item['net_r']:+.2f} |")
    lines.extend(["", "## By Vanna Regime", "", "| Regime | Trades | Wins | Win Rate | Net R |", "|---|---:|---:|---:|---:|"])
    for key, item in sorted(stats["by_vanna_regime"].items()):
        wr = (item["wins"] / item["trades"] * 100.0) if item["trades"] else 0.0
        lines.append(f"| {key} | {item['trades']} | {item['wins']} | {wr:.1f}% | {item['net_r']:+.2f} |")
    lines.extend(["", "_Generated automatically by the Intraday-Oi live heartbeat._", ""])
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


def sync_trade_ledger(
    active_state: dict[str, Any] | None,
    parsed: dict[str, Any],
    *,
    statistics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    history = _read_history()
    state = active_state or {}
    closed_trade = state.get("closed_trade") if isinstance(state.get("closed_trade"), dict) else None
    status = str(state.get("status") or "NONE").upper()
    now = parsed.get("observed_at") or parsed.get("retrieved_at") or datetime.now(timezone.utc).isoformat()

    if state:
        fe = (parsed.get("raw_series") or {}).get("fe_metrics") or {}
        regimes = fe.get("regimes") or {}
        basis = fe.get("basis") or {}
        active_payload = {
            "plan_id": state.get("plan_id"),
            "status": status,
            "execution_mode": state.get("execution_mode") or "OHLC_TRIGGER_PROXY",
            "broker_confirmed": bool(state.get("broker_confirmed")),
            "order_type": state.get("order_type"),
            "created_at_ict": state.get("origin_as_of"),
            "triggered_at_ict": state.get("entry_hit_at"),
            "entry": state.get("entry"),
            "original_sl": state.get("original_stop"),
            "active_sl": state.get("active_stop"),
            "targets": [
                {
                    "level": f"TP{i}",
                    "price": price,
                    "r": (state.get("rr") or [None] * 4)[i - 1] if i - 1 < len(state.get("rr") or []) else None,
                    "hit": i in (state.get("hit_tps") or []),
                    "hit_at": (state.get("tp_hit_times") or {}).get(str(i)),
                }
                for i, price in enumerate((state.get("targets") or [])[:4], 1)
            ],
            "current_price": state.get("current_price"),
            "unrealized_r": state.get("unrealized_r"),
            "mfe_points": _num(state.get("mfe_points")),
            "mae_points": _num(state.get("mae_points")),
            "mfe_r": _num(state.get("max_favorable_r")),
            "mae_r": _num(state.get("max_adverse_r")),
            "regime_snapshot": {
                "gamma": (parsed.get("raw_series") or {}).get("market_state", {}).get("gamma", {}).get("net_gex"),
                "vanna": regimes.get("vanna"),
                "charm": regimes.get("charm"),
                "basis_z": basis.get("basis_zscore"),
            },
            "updated_at_utc": now,
        }
    else:
        active_payload = {
            "plan_id": None,
            "status": "NONE",
            "updated_at_utc": now,
            "current_price": parsed.get("cfd_price"),
        }

    candidate_closed = []
    if closed_trade:
        candidate_closed.append(closed_trade)
    if status in {"WIN", "LOSS", "BE", "BREAKEVEN", "TP1", "TP2", "TP3", "TP4", "SL", "EXPIRED", "CLOSED", "INVALIDATED"} and state.get("plan_id"):
        candidate_closed.append(state)

    for closed_state in candidate_closed:
        plan_id = str(closed_state.get("plan_id") or "")
        if not plan_id or any(str(row.get("plan_id")) == plan_id for row in history):
            continue
        closed_status = str(closed_state.get("status") or "").upper()
        outcome = (
            "WIN" if closed_status.startswith("TP") or closed_status == "WIN"
            else "LOSS" if closed_status in {"SL", "LOSS"}
            else "BE" if closed_status in {"BE", "BREAKEVEN"}
            else "EXPIRED"
        )
        fe = (parsed.get("raw_series") or {}).get("fe_metrics") or {}
        regimes = fe.get("regimes") or {}
        history.append({
            "plan_id": plan_id,
            "created_at": closed_state.get("origin_as_of"),
            "triggered_at": closed_state.get("entry_hit_at"),
            "closed_at": closed_state.get("updated_at") or now,
            "order_type": closed_state.get("order_type"),
            "side": closed_state.get("side"),
            "entry": closed_state.get("entry"),
            "exit_price": closed_state.get("exit_price") or closed_state.get("active_stop"),
            "outcome": outcome,
            "realized_r": closed_state.get("r_multiple"),
            "mfe_r": closed_state.get("max_favorable_r"),
            "mae_r": closed_state.get("max_adverse_r"),
            "duration_mins": _duration_minutes(closed_state.get("origin_as_of"), closed_state.get("updated_at") or now),
            "gamma_regime": "POSITIVE" if (
                (_num((parsed.get("raw_series") or {}).get("market_state", {}).get("gamma", {}).get("net_gex")) or 0.0) > 0
            ) else "NEGATIVE",
            "vanna_regime": regimes.get("vanna"),
            "charm_regime": regimes.get("charm"),
        })
        HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        with HISTORY_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(_json_safe(history[-1]), ensure_ascii=False) + "\n")

    _write_json(ACTIVE_PATH, active_payload)
    _write_report(history)
    return {"active_status": status, "history_count": len(history), "performance": _performance(history)}
