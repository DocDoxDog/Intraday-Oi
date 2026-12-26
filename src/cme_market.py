"""Supplemental CME Gold futures market data.

The CME quotes page is treated as a reference/secondary source. We extract only
publicly rendered fields and never treat the page as a real-time validation feed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
import re
from typing import Any, Callable

import requests

from .cme_products import get_cme_product

CME_GOLD_QUOTES_URL = "https://www.cmegroup.com/markets/metals/precious/gold/quotes"


@dataclass(frozen=True)
class CmeGoldContract:
    month: str
    symbol: str
    last: float | None
    change: float | None
    change_pct: float | None
    volume: int | None
    updated_at: str | None


@dataclass(frozen=True)
class CmeGoldSnapshot:
    source: str
    fetched_at: str
    page_updated_at: str | None
    nearest_contract: dict[str, Any] | None
    dominant_contract: dict[str, Any] | None
    cvol: float | None
    cvol_change: float | None
    curve_delta: float | None
    curve_regime: str
    rollover_ratio: float | None
    price_vol_regime: str
    anchor_diff: float | None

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
            text = " ".join("".join(self._cell).split())
            self._row.append(text)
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
    text = str(value).strip().replace(",", "").replace("%", "")
    match = re.search(r"[-+]?\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _int(value: object) -> int | None:
    value_num = _num(value)
    return int(value_num) if value_num is not None else None


def _parse_contract_month(value: str) -> str:
    match = re.search(r"\b([A-Z]{3})\s+(\d{4})", value.upper())
    return f"{match.group(1)} {match.group(2)}" if match else value.strip()


def _parse_rows(html: str, product_symbol: str = "GC") -> list[CmeGoldContract]:
    parser = _TableParser()
    parser.feed(html)
    contracts: list[CmeGoldContract] = []

    for row in parser.rows:
        if len(row) < 10:
            continue
        first = row[0].strip().upper()
        symbol_match = re.search(rf"{re.escape(product_symbol)}[A-Z]\d", first)
        if not symbol_match:
            continue
        last = _num(row[3])
        if last is None:
            continue
        change = _num(row[4])
        volume = _int(row[9])
        updated = re.sub(r"<[^>]+>", " ", row[10]) if len(row) > 10 else ""
        contracts.append(
            CmeGoldContract(
                month=_parse_contract_month(first),
                symbol=symbol_match.group(0),
                last=last,
                change=change,
                change_pct=(
                    change / (last - change) * 100.0
                    if change is not None and (last - change) != 0
                    else None
                ),
                volume=volume,
                updated_at=" ".join(updated.split()) or None,
            )
        )
    return contracts


def _month_key(month: str) -> tuple[int, int] | None:
    parts = month.split()
    if len(parts) != 2:
        return None
    months = {
        "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
        "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
    }
    try:
        return int(parts[1]), months[parts[0]]
    except (ValueError, KeyError):
        return None


def _cvol(text: str) -> tuple[float | None, float | None, str | None]:
    match = re.search(
        r"Cvol:\s*([-+]?\d+(?:\.\d+)?).*?Change:\s*([-+]?\d+(?:\.\d+)?)",
        text,
        flags=re.I | re.S,
    )
    if not match:
        return None, None, None
    return _num(match.group(1)), _num(match.group(2)), None


def _page_updated(text: str) -> str | None:
    match = re.search(
        r"Last Updated\s+([0-9]{1,2} [A-Z][a-z]{2} [0-9]{4} [0-9:]+ (?:AM|PM) CT)",
        text,
    )
    return match.group(1) if match else None


def _regime(cvol: float | None, cvol_change: float | None, dominant_change: float | None) -> str:
    if cvol is None or cvol_change is None:
        return "UNKNOWN"
    threshold = max(0.20, abs(cvol) * 0.005)
    if abs(cvol_change) < threshold:
        return "FLAT"
    vol_state = "UP" if cvol_change > 0 else "DOWN"
    if dominant_change is None or abs(dominant_change) < max(0.10, abs(cvol) * 0):
        return f"VOL_{vol_state}"
    price_state = "UP" if dominant_change > 0 else "DOWN"
    return f"{price_state}_PRICE_{vol_state}"


def fetch_cme_product_snapshot(
    product_symbol: str,
    *,
    timeout_seconds: int = 15,
    fetcher: Callable[..., Any] = requests.get,
    observed_price: float | None = None,
) -> dict[str, Any]:
    """Fetch a product-specific CME quotes page without mixing contract units."""
    product = get_cme_product(product_symbol)
    symbol = product["symbol"]
    fetched_at = datetime.now(timezone.utc).isoformat()
    response = fetcher(
        product["quote_url"],
        timeout=timeout_seconds,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; Intraday-Oi-CME/1.0)",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    response.raise_for_status()
    html = str(getattr(response, "text", "") or "")
    if len(html) < 200:
        raise ValueError("CME_PAGE_TOO_SHORT" if symbol == "GC" else f"CME_{symbol}_PAGE_TOO_SHORT")

    contracts = _parse_rows(html, product_symbol=symbol)
    if not contracts:
        raise ValueError("CME_GOLD_CONTRACT_ROWS_NOT_FOUND" if symbol == "GC" else f"CME_{symbol}_CONTRACT_ROWS_NOT_FOUND")

    with_volume = [c for c in contracts if (c.volume or 0) > 0]
    nearest = with_volume[0] if with_volume else contracts[0]
    dominant = max(with_volume or contracts, key=lambda c: c.volume or 0)

    key = _month_key(dominant.month)
    later = [
        c for c in contracts
        if c.last is not None
        and key is not None
        and _month_key(c.month) is not None
        and _month_key(c.month) > key
    ]
    later = sorted(later, key=lambda c: _month_key(c.month) or (9999, 99))
    curve_delta = (
        round(later[0].last - dominant.last, 6)
        if later and dominant.last is not None
        else None
    )
    if curve_delta is None:
        curve_regime = "UNKNOWN"
    elif curve_delta > 0.05:
        curve_regime = "CONTANGO"
    elif curve_delta < -0.05:
        curve_regime = "BACKWARDATION"
    else:
        curve_regime = "FLAT"

    rollover_ratio = (
        nearest.volume / dominant.volume
        if nearest.volume is not None and dominant.volume not in (None, 0)
        else None
    )
    page_text = re.sub(r"<[^>]+>", " ", html)
    cvol, cvol_change, _ = _cvol(page_text)
    price_vol_regime = _regime(cvol, cvol_change, dominant.change)
    anchor_diff = (
        round(dominant.last - float(observed_price), 6)
        if observed_price is not None and dominant.last is not None
        else None
    )

    return {
        "source": "CME_GOLD_QUOTES" if symbol == "GC" else f"CME_{symbol}_QUOTES",
        "product_symbol": symbol,
        "product_name": product["name"],
        "asset_class": product["asset_class"],
        "exchange": product["exchange"],
        "contract_unit": product["contract_unit"],
        "price_unit": product["price_unit"],
        "role": "SUPPLEMENTAL_CME_CROSS_ASSET_REFERENCE",
        "fetched_at": fetched_at,
        "page_updated_at": _page_updated(page_text),
        "market_data_delay": "DELAYED_AT_LEAST_10_MINUTES",
        "nearest_contract": asdict(nearest) if nearest else None,
        "dominant_contract": asdict(dominant) if dominant else None,
        "cvol": cvol,
        "cvol_change": cvol_change,
        "curve_delta": curve_delta,
        "curve_regime": curve_regime,
        "rollover_ratio": rollover_ratio,
        "price_vol_regime": price_vol_regime,
        "anchor_diff": anchor_diff,
    }


def fetch_cme_gold_snapshot(
    *,
    timeout_seconds: int = 15,
    fetcher: Callable[..., Any] = requests.get,
    observed_price: float | None = None,
) -> dict[str, Any]:
    """Backward-compatible Gold wrapper."""
    return fetch_cme_product_snapshot(
        "GC",
        timeout_seconds=timeout_seconds,
        fetcher=fetcher,
        observed_price=observed_price,
    )

def enrich_parsed_with_cme(parsed: dict[str, Any]) -> dict[str, Any]:
    """Attach Gold plus independent Silver/WTI quote references.

    SI and CL remain supplemental, status-bearing cross-asset context. They are
    never converted with the Gold spot basis or used to alter Gold execution.
    """
    observed_price = parsed.get("future_price")
    try:
        observed_price = float(observed_price) if observed_price is not None else None
    except (TypeError, ValueError):
        observed_price = None

    raw = parsed.setdefault("raw_series", {})
    try:
        raw["cme_gold"] = fetch_cme_gold_snapshot(observed_price=observed_price)
    except Exception as exc:
        raw["cme_gold"] = {
            "source": "CME_GC_QUOTES",
            "product_symbol": "GC",
            "status": "ERROR",
            "error": type(exc).__name__,
            "role": "SUPPLEMENTAL_CME_REFERENCE",
        }
        print(f"⚠️  CME Gold reference scrape unavailable: {type(exc).__name__}: {exc}")

    related: dict[str, Any] = {}
    for symbol in ("SI", "CL"):
        try:
            related[symbol] = {
                **fetch_cme_product_snapshot(symbol, timeout_seconds=12),
                "status": "OK",
            }
        except Exception as exc:
            related[symbol] = {
                "product_symbol": symbol,
                "product_name": get_cme_product(symbol)["name"],
                "status": "ERROR",
                "error": type(exc).__name__,
                "role": "SUPPLEMENTAL_CME_CROSS_ASSET_REFERENCE",
            }
            print(
                f"⚠️  CME {symbol} cross-asset quote unavailable: {type(exc).__name__}: {exc}",
                flush=True,
            )
    raw["cme_related_products"] = related
    return parsed


__all__ = [
    "CME_GOLD_QUOTES_URL",
    "fetch_cme_gold_snapshot",
    "fetch_cme_product_snapshot",
    "enrich_parsed_with_cme",
]
