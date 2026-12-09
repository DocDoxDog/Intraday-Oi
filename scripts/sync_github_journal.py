"""Export live trade ledger and recent OHLCV warehouse data for GitHub archival."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


from src.github_trade_ledger import _read_history, _write_report
from src.ohlcv_store import export_monthly_csv_gz, load_market_ohlcv
from src.supabase_client import get_client


def main() -> int:
    try:
        client = get_client()
    except Exception as exc:
        client = None
        print(f"⚠️ Supabase client unavailable for OHLCV archive: {type(exc).__name__}: {exc}")
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=62)
    for symbol in ("XAUUSD", "GC"):
        for timeframe in ("m5", "m15", "h1", "h4"):
            try:
                if client is None:
                    continue
                rows = load_market_ohlcv(
                    client,
                    symbol=symbol,
                    timeframe=timeframe,
                    start_utc=start,
                    end_utc=now,
                    limit=20000,
                )
                paths = export_monthly_csv_gz(
                    rows,
                    symbol=symbol,
                    timeframe=timeframe,
                    output_root="data/ohlcv",
                )
                print(f"{symbol} {timeframe}: rows={len(rows)} archives={len(paths)}")
            except Exception as exc:
                print(f"⚠️ {symbol} {timeframe} archive skipped: {type(exc).__name__}: {exc}")

    history = _read_history()
    _write_report(history)
    Path("data/journal").mkdir(parents=True, exist_ok=True)
    print(f"trade history rows={len(history)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
