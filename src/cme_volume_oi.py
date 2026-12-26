"""CME Gold futures daily Volume & Open Interest reference scraper.

This is a daily/final-or-preliminary reference series, not an intraday feed.
Open interest is treated as participation/positioning context only; an OI
increase is never interpreted as a long/short direction by itself.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
import re
from typing import Any, Callable

import requests

from .cme_products import get_cme_product

CME_GOLD_VOLUME_OI_URL = "https://www.cmegroup.com/markets/metals/precious/gold/volume"


@dataclass(frozen=True)
class CmeGoldMonthOI:
    month: str
    volume: int | None
    open_interest: int | None
    oi_change: int | None


@dataclass(frozen=True)
class CmeGoldVolumeOI:
    source: str
    fetched_at: str
    data_status: str
    trade_date: str | None
    page_updated_at: str | None
    total_volume: int | None
    total_volume_change: int | None
    total_open_interest: int | None
    total_open_interest_change: int | None
    dominant_contract: dict[str, Any] | None
    dominant_oi_share: float | None
    participation_regime: str
    months: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "tr":
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"td", "th"} and self._row is not None and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _num(value: object) -> float | None:
    if value in (None, ""):
        return None
    match = re.search(r"[-+]?\d[\d,]*(?:\.\d+)?", str(value).strip())
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return None


def _int(value: object) -> int | None:
    n = _num(value)
    return int(n) if n is not None else None


def _status(text: str) -> str:
    if re.search(r"\bPreliminary Data\b", text, flags=re.I):
        return "PRELIMINARY"
    if re.search(r"\bFinal Data\b", text, flags=re.I):
        return "FINAL"
    return "UNKNOWN"


def _trade_date(text: str) -> str | None:
    match = re.search(
        r"Trade Date\s+([A-Z][a-z]+,\s+\d{1,2}\s+[A-Z][a-z]{2}\s+\d{4})",
        text,
    )
    return match.group(1) if match else None


def _page_updated(text: str) -> str | None:
    match = re.search(
        r"Last Updated\s+([0-9]{1,2} [A-Z][a-z]{2} [0-9]{4} [0-9:]+ (?:AM|PM) CT)",
        text,
    )
    return match.group(1) if match else None


def _parse_month_rows(rows: list[list[str]]) -> list[CmeGoldMonthOI]:
    months: list[CmeGoldMonthOI] = []
    for row in rows:
        if len(row) < 12:
            continue
        label = row[0].strip().upper()
        if not re.fullmatch(r"(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC) \d{4}", label):
            continue
        months.append(
            CmeGoldMonthOI(
                month=label,
                volume=_int(row[4]),
                open_interest=_int(row[10]),
                oi_change=_int(row[11]),
            )
        )
    return months


def _participation_regime(total_volume: int | None, oi_change: int | None) -> str:
    if total_volume is None or oi_change is None:
        return "UNKNOWN"
    if total_volume <= 0:
        return "NO_VOLUME"
    if oi_change > 0:
        return "O_ACTIVE_INCREASE"
    if oi_change < 0:
        return "O_ACTIVE_DECREASE"
    return "O_FLAT"


def fetch_cme_product_volume_oi(
    product_symbol: str,
    *,
    timeout_seconds: int = 15,
    fetcher: Callable[..., Any] = requests.get,
) -> dict[str, Any]:
    """Fetch one CME product's daily/final-or-preliminary Volume & OI page."""
    product = get_cme_product(product_symbol)
    symbol = product["symbol"]
    fetched_at = datetime.now(timezone.utc).isoformat()
    response = fetcher(
        product["volume_oi_url"],
        timeout=timeout_seconds,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; Intraday-Oi-CME/1.0)",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    response.raise_for_status()
    html = str(getattr(response, "text", "") or "")
    if len(html) < 200:
        raise ValueError("CME_VOLUME_OI_PAGE_TOO_SHORT" if symbol == "GC" else f"CME_{symbol}_VOLUME_OI_PAGE_TOO_SHORT")

    text = re.sub(r"<[^>]+>", " ", html)
    text = " ".join(text.split())
    parser = _TableParser()
    parser.feed(html)

    months = _parse_month_rows(parser.rows)
    if not months:
        raise ValueError("CME_GOLD_VOLUME_OI_ROWS_NOT_FOUND" if symbol == "GC" else f"CME_{symbol}_VOLUME_OI_ROWS_NOT_FOUND")

    totals_match = re.search(
        r"Totals\s+Globex\s+Open\s*Outcry\s+PNT/?\s*ClearPort\s+Total\s*Volume.*?"
        r"(?:\s)([\d,]+)\s+[\d,]+\s+[\d,]+\s+([\d,]+)\s+[\d,]+\s+[\d,]+\s+[\d,]+\s+[\d,]+\s+[\d,]+\s+([\d,]+)\s+([+-]?[\d,]+)",
        text,
        flags=re.I | re.S,
    )
    if totals_match:
        total_volume = _int(totals_match.group(2))
        total_open_interest = _int(totals_match.group(3))
        total_open_interest_change = _int(totals_match.group(4))
    else:
        total_volume = sum(x.volume or 0 for x in months) or None
        total_open_interest = sum(x.open_interest or 0 for x in months) or None
        total_open_interest_change = sum(x.oi_change or 0 for x in months)

    dominant = max(
        (m for m in months if (m.volume or 0) > 0),
        key=lambda m: m.volume or 0,
        default=None,
    )
    dominant_dict = asdict(dominant) if dominant else None
    oi_share = (
        dominant.open_interest / total_open_interest
        if dominant and dominant.open_interest is not None and total_open_interest not in (None, 0)
        else None
    )

    return {
        "source": f"CME_{symbol}_VOLUME_OI",
        "product_symbol": symbol,
        "product_name": product["name"],
        "asset_class": product["asset_class"],
        "exchange": product["exchange"],
        "contract_unit": product["contract_unit"],
        "price_unit": product["price_unit"],
        "role": "SUPPLEMENTAL_CME_CROSS_ASSET_REFERENCE",
        "fetched_at": fetched_at,
        "data_status": _status(text),
        "trade_date": _trade_date(text),
        "page_updated_at": _page_updated(text),
        "total_volume": total_volume,
        "total_volume_change": None,
        "total_open_interest": total_open_interest,
        "total_open_interest_change": total_open_interest_change,
        "dominant_contract": dominant_dict,
        "dominant_oi_share": oi_share,
        "participation_regime": _participation_regime(total_volume, total_open_interest_change),
        "months": [asdict(x) for x in months],
    }


def fetch_cme_gold_volume_oi(
    *,
    timeout_seconds: int = 15,
    fetcher: Callable[..., Any] = requests.get,
) -> dict[str, Any]:
    """Backward-compatible Gold wrapper."""
    return fetch_cme_product_volume_oi(
        "GC",
        timeout_seconds=timeout_seconds,
        fetcher=fetcher,
    )

def enrich_parsed_with_cme_volume_oi(parsed: dict[str, Any]) -> dict[str, Any]:
    """Attach the Gold daily report and independent SI/CL daily references."""
    raw = parsed.setdefault("raw_series", {})
    try:
        raw["cme_gold_volume_oi"] = fetch_cme_gold_volume_oi()
    except Exception as exc:
        raw["cme_gold_volume_oi"] = {
            "source": "CME_GC_VOLUME_OI",
            "product_symbol": "GC",
            "status": "ERROR",
            "error": type(exc).__name__,
            "role": "SUPPLEMENTAL_CME_REFERENCE",
        }
        print(f"⚠️  CME Gold Volume/OI reference unavailable: {type(exc).__name__}: {exc}")

    related = raw.setdefault("cme_related_products", {})
    for symbol in ("SI", "CL"):
        try:
            related.setdefault(symbol, {}).update({
                **fetch_cme_product_volume_oi(symbol, timeout_seconds=12),
                "volume_oi_status": "OK",
            })
        except Exception as exc:
            existing = related.setdefault(symbol, {
                "product_symbol": symbol,
                "product_name": get_cme_product(symbol)["name"],
                "role": "SUPPLEMENTAL_CME_CROSS_ASSET_REFERENCE",
            })
            existing["volume_oi_status"] = "ERROR"
            existing["volume_oi_error"] = type(exc).__name__
            print(
                f"⚠️  CME {symbol} Volume/OI reference unavailable: {type(exc).__name__}: {exc}",
                flush=True,
            )
    return parsed


__all__ = [
    "CME_GOLD_VOLUME_OI_URL",
    "fetch_cme_gold_volume_oi",
    "fetch_cme_product_volume_oi",
    "enrich_parsed_with_cme_volume_oi",
]
