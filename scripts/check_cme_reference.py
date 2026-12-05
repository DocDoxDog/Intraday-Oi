"""CI health probe for the supplemental CME Gold reference scraper."""
from __future__ import annotations

import json
import sys

from src.cme_market import fetch_cme_gold_snapshot


def main() -> int:
    data = fetch_cme_gold_snapshot()
    dominant = data.get("dominant_contract") or {}
    required = {
        "dominant_symbol": dominant.get("symbol"),
        "dominant_volume": dominant.get("volume"),
        "cvol": data.get("cvol"),
        "curve_regime": data.get("curve_regime"),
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
