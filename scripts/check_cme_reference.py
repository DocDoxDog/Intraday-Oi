"""CI health probe for the supplemental CME Gold reference scraper."""
from __future__ import annotations

import json
import sys

from src.cme_market import fetch_cme_gold_snapshot
from src.cme_volume_oi import fetch_cme_gold_volume_oi


def main() -> int:
    data = fetch_cme_gold_snapshot()
    voi = fetch_cme_gold_volume_oi()
    dominant = data.get("dominant_contract") or {}
    voi_dominant = voi.get("dominant_contract") or {}
    required = {
        "dominant_symbol": dominant.get("symbol"),
        "dominant_volume": dominant.get("volume"),
        "cvol": data.get("cvol"),
        "curve_regime": data.get("curve_regime"),
        "voi_trade_date": voi.get("trade_date"),
        "voi_total_open_interest": voi.get("total_open_interest"),
        "voi_dominant_month": voi_dominant.get("month"),
        "voi_dominant_oi": voi_dominant.get("open_interest"),
    }
    print(json.dumps(required, ensure_ascii=False, sort_keys=True))
    missing = [key for key, value in required.items() if value in (None, "", "UNKNOWN")]
    if missing:
        print("CME health failed: missing=" + ",".join(missing), file=sys.stderr)
        return 1
    if int(dominant.get("volume") or 0) <= 0:
        print("CME health failed: dominant volume <= 0", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
