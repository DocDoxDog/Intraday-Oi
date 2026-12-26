"""Read-only CME Silver/WTI public-page diagnostic.

This script fetches only public CME quote and Volume/OI pages. It does not
connect to Supabase, send notifications, invoke the live trading pipeline, or
place orders. The report contains sanitized market fields, never raw HTML.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cme_market import fetch_cme_product_snapshot  # noqa: E402
from src.cme_products import get_cme_product  # noqa: E402
from src.cme_volume_oi import fetch_cme_product_volume_oi  # noqa: E402
from src.cme_options_analytics import fetch_cme_options_analytics  # noqa: E402


def _contract_summary(value: Any, *, volume_oi: bool = False) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    fields = ("month", "open_interest", "oi_change") if volume_oi else (
        "symbol", "last", "change", "change_pct", "volume", "updated_at"
    )
    return {key: value.get(key) for key in fields}


def build_report(timeout_seconds: int = 12) -> dict[str, Any]:
    checked_at = datetime.now(timezone.utc).isoformat()
    products: dict[str, Any] = {}
    for symbol in ("SI", "CL"):
        product = get_cme_product(symbol)
        record: dict[str, Any] = {
            "symbol": symbol,
            "alias": "XAG" if symbol == "SI" else "OIL",
            "name": product["name"],
            "exchange": product["exchange"],
            "quote": {"status": "ERROR"},
            "volume_oi": {"status": "ERROR"},
        }

        try:
            quote = fetch_cme_product_snapshot(symbol, timeout_seconds=timeout_seconds)
            record["quote"] = {
                "status": "OK",
                "product_symbol": quote.get("product_symbol"),
                "page_updated_at": quote.get("page_updated_at"),
                "dominant_contract": _contract_summary(quote.get("dominant_contract")),
                "curve_regime": quote.get("curve_regime"),
                "curve_delta": quote.get("curve_delta"),
                "cvol": quote.get("cvol"),
                "cvol_change": quote.get("cvol_change"),
                "price_unit": quote.get("price_unit"),
                "role": quote.get("role"),
            }
        except Exception as exc:
            response = getattr(exc, "response", None)
            record["quote"] = {
                "status": "ERROR",
                "error": type(exc).__name__,
                "http_status": getattr(response, "status_code", None),
            }

        try:
            volume_oi = fetch_cme_product_volume_oi(
                symbol, timeout_seconds=timeout_seconds
            )
            record["volume_oi"] = {
                "status": "OK",
                "data_status": volume_oi.get("data_status"),
                "trade_date": volume_oi.get("trade_date"),
                "page_updated_at": volume_oi.get("page_updated_at"),
                "total_volume": volume_oi.get("total_volume"),
                "total_open_interest": volume_oi.get("total_open_interest"),
                "total_open_interest_change": volume_oi.get("total_open_interest_change"),
                "dominant_contract": _contract_summary(
                    volume_oi.get("dominant_contract"), volume_oi=True
                ),
                "role": volume_oi.get("role"),
            }
        except Exception as exc:
            response = getattr(exc, "response", None)
            record["volume_oi"] = {
                "status": "ERROR",
                "error": type(exc).__name__,
                "http_status": getattr(response, "status_code", None),
            }

        record["status"] = (
            "OK"
            if record["quote"]["status"] == "OK"
            and record["volume_oi"]["status"] == "OK"
            else "PARTIAL"
        )
        products[symbol] = record

    options_api = fetch_cme_options_analytics(product_symbols=("SI", "CL"), max_pages=5)
    for symbol in ("SI", "CL"):
        api_packet = (options_api.get("products") or {}).get(symbol) or {}
        products[symbol]["options_analytics"] = {
            "status": api_packet.get("status") or options_api.get("status") or "UNKNOWN",
            "entitlement_status": api_packet.get("entitlement_status") or "UNKNOWN",
            "business_date": api_packet.get("business_date"),
            "source_timestamp": api_packet.get("source_timestamp"),
            "timestamp_status": api_packet.get("timestamp_status"),
            "contract_count": api_packet.get("contract_count", 0),
            "option_row_count": api_packet.get("option_row_count", 0),
            "two_sided_row_count": api_packet.get("two_sided_row_count", 0),
            "rows_truncated": api_packet.get("rows_truncated", False),
        }

    statuses = [item["status"] for item in products.values()]
    status = "OK" if all(item == "OK" for item in statuses) else "PARTIAL"
    return {
        "version": "cme-cross-asset-diagnostic-v1",
        "checked_at": checked_at,
        "mode": "READ_ONLY",
        "status": status,
        "options_api": {
            "status": options_api.get("status") or "UNKNOWN",
            "fetched_at": options_api.get("fetched_at"),
            "entitlement_response_pages": options_api.get("entitlement_response_pages"),
            "latest_response_pages": options_api.get("latest_response_pages"),
            "data_limitations": options_api.get("data_limitations") or [],
        },
        "products": products,
        "safety": {
            "supabase_access": False,
            "customer_notifications": False,
            "live_pipeline": False,
            "order_routing": False,
            "raw_html_included": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default="artifacts/cme-cross-asset-diagnostic.json",
        help="Path for the sanitized JSON diagnostic report",
    )
    parser.add_argument("--timeout", type=int, default=12)
    args = parser.parse_args()

    report = build_report(timeout_seconds=max(5, min(30, args.timeout)))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0  # Report partial/unavailable feeds in JSON; this read-only probe is not a CI data-availability gate.


if __name__ == "__main__":
    raise SystemExit(main())
