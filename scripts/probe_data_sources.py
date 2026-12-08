"""Manual, read-only probes for CME DataMine EOD and CFTC COT.

This tool never scrapes Forex Factory and never guesses a FedWatch endpoint.
Run it explicitly from the repository root or pass the supported flags.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - python-dotenv is a project dependency
    load_dotenv = None

from src.cftc_cot import CFTCError, fetch_cot_rows
from src.cme_datamine import CMEDataMineClient, DataMineError


def print_capability_summary() -> None:
    print("Intraday-OI data-source probe (read-only; no live Forex Factory request)")
    print("CME DataMine EOD: OAuth entitlement list is implemented; requires CME_DATAMINE_API_ID and CME_DATAMINE_API_PASSWORD.")
    print("CFTC COT: official Disaggregated Combined weekly report query is implemented; it is not a CME feed.")
    print("CME FedWatch: not queried; endpoint/schema/auth must be supplied by CME before a client is added.")
    print("Forex Factory: existing project adapter reads weekly calendar JSON and, by default, Calendar HTML for Actual; this probe does not run it.")
    print("Forex Factory News: no project adapter was confirmed; rights review is required before adding ingestion or redistribution.")


def _json_print(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, default=str))


def run_cme(product_codes: list[str], limit: int, check_headers: bool) -> int:
    client = CMEDataMineClient()
    results: dict[str, object] = {}
    status = 0
    for code in product_codes:
        if not re.fullmatch(r"[A-Z0-9]{1,8}", code):
            print(f"CME product code rejected: {code!r}", file=sys.stderr)
            status = 2
            continue
        try:
            files = client.list_entitled_files(category_code="EOD", product_code=code, limit=limit)
            product_result: dict[str, object] = {"status": "OK", "entitled_file_count": len(files), "files": files}
            if check_headers and files:
                file_id = files[0].get("file_id")
                if file_id:
                    product_result["download_headers_only"] = client.check_download_headers(str(file_id))
                else:
                    product_result["download_headers_only"] = {"status": "SKIPPED", "reason": "missing file_id in response"}
            results[code] = product_result
        except DataMineError as exc:
            results[code] = {"status": "ERROR", "code": str(exc)}
            status = 1
    _json_print({"source": "CME DataMine", "category": "EOD", "retrieved_at": datetime.now(timezone.utc).isoformat(), "products": results})
    return status


def run_cot(market_contains: str, limit: int) -> int:
    try:
        rows = fetch_cot_rows(market_contains=market_contains, limit=limit)
    except (CFTCError, ValueError) as exc:
        _json_print({"source": "CFTC COT", "status": "ERROR", "code": str(exc)})
        return 1
    _json_print({
        "source": "CFTC Disaggregated Combined COT",
        "dataset": "kh3c-gbw2",
        "frequency": "weekly",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "row_count": len(rows),
        "rows": rows,
    })
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only CME DataMine and CFTC COT capability probes")
    parser.add_argument("--summary", action="store_true", help="print capability status only; default if no probe is selected")
    parser.add_argument("--cme-eod", action="store_true", help="query entitled EOD files for the selected product codes")
    parser.add_argument("--product-codes", default="GC,OG", help="comma-separated CME product codes (default: GC,OG)")
    parser.add_argument("--limit", type=int, default=3, help="maximum records returned per request (1..100)")
    parser.add_argument("--check-download-headers", action="store_true", help="check headers_only for the first entitled file per product; no file body")
    parser.add_argument("--cftc-cot", action="store_true", help="query a bounded recent CFTC COT sample")
    parser.add_argument("--market-contains", default="GOLD", help="CFTC contract_market_name substring (default: GOLD)")
    parser.add_argument("--fedwatch", action="store_true", help="show FedWatch integration status; does not make a network request")
    return parser


def main(argv: list[str] | None = None) -> int:
    if load_dotenv is not None:
        load_dotenv(ROOT / ".env", override=False)
    parser = build_parser()
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 100:
        parser.error("--limit must be between 1 and 100")

    selected = args.cme_eod or args.cftc_cot or args.fedwatch
    if args.summary or not selected:
        print_capability_summary()
    if args.fedwatch:
        print("FedWatch status: BLOCKED_PENDING_CME_API_DOCUMENTATION_AND_ENTITLEMENT")

    exit_status = 0
    if args.cme_eod:
        codes = [item.strip().upper() for item in args.product_codes.split(",") if item.strip()]
        exit_status = max(exit_status, run_cme(codes, args.limit, args.check_download_headers))
    if args.cftc_cot:
        exit_status = max(exit_status, run_cot(args.market_contains, args.limit))
    return exit_status


if __name__ == "__main__":
    raise SystemExit(main())
