"""Export a point-in-time options research dataset from Supabase.

Research only. The exporter uses options snapshots as-of their capture time,
then labels them with strictly future M5 bars. No rows are written to Supabase.
"""
from __future__ import annotations

import json
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.supabase_client import get_client
from src.options_model_benchmark import evaluate_models


def _dt(value: Any) -> datetime:
    text = str(value)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def _future_close(bars: list[dict[str, Any]], times: list[datetime], after: datetime) -> float | None:
    i = bisect_left(times, after)
    while i < len(bars):
        close = bars[i].get("close")
        if close not in (None, ""):
            return float(close)
        i += 1
    return None


def _load_all(table: str, columns: str, *, batch: int = 500) -> list[dict[str, Any]]:
    client = get_client()
    out: list[dict[str, Any]] = []
    start = 0
    order_col = "captured_at" if table == "options_flow_snapshots" else "bar_time"
    while True:
        result = (
            client.table(table)
            .select(columns)
            .order(order_col)
            .range(start, start + batch - 1)
            .execute()
        )
        rows = result.data or []
        out.extend(rows)
        if len(rows) < batch:
            break
        start += batch
    return out


def build_dataset() -> list[dict[str, Any]]:
    snapshots = _load_all(
        "options_flow_snapshots",
        "captured_at,future_price,cfd_price,basis_diff,vol,dte,future_chg,raw_series",
    )
    bars = _load_all(
        "market_bars",
        "bar_time,open,high,low,close,instrument,timeframe,is_final",
    )
    m5 = [
        row for row in bars
        if str(row.get("instrument") or "") == "XAU/USD"
        and str(row.get("timeframe") or "").lower() == "m5"
        and row.get("is_final") is not False
    ]
    m5.sort(key=lambda row: _dt(row["bar_time"]))
    times = [_dt(row["bar_time"]) for row in m5]

    dataset: list[dict[str, Any]] = []
    for snapshot in snapshots:
        current = snapshot.get("cfd_price")
        captured = snapshot.get("captured_at")
        if current in (None, "") or not captured:
            continue
        current = float(current)
        t0 = _dt(captured)
        future_30 = _future_close(m5, times, t0 + timedelta(minutes=30))
        future_60 = _future_close(m5, times, t0 + timedelta(minutes=60))
        future_120 = _future_close(m5, times, t0 + timedelta(minutes=120))
        if future_30 is None or future_60 is None or future_120 is None:
            continue

        raw = snapshot.get("raw_series") or {}
        if isinstance(raw, str):
            raw = json.loads(raw)
        state = raw.get("market_state") if isinstance(raw, dict) else {}
        state = state if isinstance(state, dict) else {}

        dataset.append({
            "captured_at": captured,
            "cfd_price": current,
            "future_price": snapshot.get("future_price"),
            "basis_diff": snapshot.get("basis_diff"),
            "vol": snapshot.get("vol"),
            "dte": snapshot.get("dte"),
            "future_chg": snapshot.get("future_chg"),
            "market_state": state,
            "raw_series": raw,
            "future_return_30m": future_30 / current - 1.0,
            "future_return_60m": future_60 / current - 1.0,
            "future_return_120m": future_120 / current - 1.0,
        })

    dataset.sort(key=lambda row: _dt(row["captured_at"]))
    return dataset


def main() -> int:
    out_dir = Path("research/output")
    out_dir.mkdir(parents=True, exist_ok=True)
    dataset = build_dataset()

    dataset_path = out_dir / "options_research_dataset.jsonl"
    with dataset_path.open("w", encoding="utf-8") as fh:
        for row in dataset:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    report = {
        "dataset": {
            "rows": len(dataset),
            "first": dataset[0]["captured_at"] if dataset else None,
            "last": dataset[-1]["captured_at"] if dataset else None,
        },
        "benchmarks": {
            target: evaluate_models(dataset, target=target)
            for target in ("future_return_30m", "future_return_60m", "future_return_120m")
        },
    }
    report_path = out_dir / "options_model_report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
