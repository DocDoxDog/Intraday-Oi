"""Official CME Options Analytics REST API client.

Provides five-minute Greeks/IV snapshots for entitled CME products. This is
supplemental analytics only: CME documents that this API does NOT provide
options open interest, volume, or option settlement data.

Credentials are read from CME_OAUTH_API_ID and CME_OAUTH_API_PASSWORD.
No credentials are read, written, or logged at import time.
"""
from __future__ import annotations

from datetime import datetime, timezone
import os
import time
from typing import Any, Callable

import requests

from .cme_products import get_cme_product

CME_OAUTH_TOKEN_URL = "https://auth.cmegroup.com/as/token.oauth2"
CME_OPTIONS_ANALYTICS_BASE_URL = "https://markets.api.cmegroup.com/greeks/v1"
CME_OPTIONS_ANALYTICS_VERSION = "cme-options-analytics-v1"
DEFAULT_USER_AGENT = "Intraday-Oi/1.0"


class CmeOptionsAnalyticsError(RuntimeError):
    """Sanitized CME API integration error; never contains credentials."""


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _timestamp(value: Any) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    # CME's message guide describes a timestamp; accept ISO-8601 only when
    # timezone-aware so that no local/UTC offset is inferred.
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc).isoformat()


def _business_date(value: Any) -> str | None:
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date().isoformat()
    except (TypeError, ValueError):
        return None


def _payload_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    return {}


def _error_status(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    if status_code == 401:
        return "NOT_ENTITLED_OR_AUTH_FAILED"
    if status_code == 403:
        return "NOT_ENTITLED"
    if status_code == 429:
        return "RATE_LIMITED"
    if isinstance(exc, requests.Timeout):
        return "TIMEOUT"
    if isinstance(exc, requests.RequestException):
        return "TRANSPORT_ERROR"
    if isinstance(exc, CmeOptionsAnalyticsError):
        return str(exc)
    return "SOURCE_ERROR"


class CmeOptionsAnalyticsClient:
    """Small OAuth client with process-local token caching and bounded paging."""

    def __init__(
        self,
        *,
        api_id: str,
        api_password: str,
        session: Any | None = None,
        token_url: str = CME_OAUTH_TOKEN_URL,
        base_url: str = CME_OPTIONS_ANALYTICS_BASE_URL,
        user_agent: str = DEFAULT_USER_AGENT,
        application_name: str = "Intraday-Oi",
        application_vendor: str = "DocDoxDog",
        application_version: str = "1.0",
        clock: Callable[[], float] = time.time,
        timeout_seconds: float = 12.0,
    ) -> None:
        if not api_id or not api_password:
            raise CmeOptionsAnalyticsError("CONFIG_MISSING")
        self.api_id = api_id
        self.api_password = api_password
        self.session = session or requests.Session()
        self.token_url = token_url
        self.base_url = base_url.rstrip("/")
        self.clock = clock
        self.timeout_seconds = max(3.0, min(30.0, float(timeout_seconds)))
        self.user_agent = user_agent
        self.application_headers = {
            "User-Agent": user_agent,
            "CME-Application-Name": application_name,
            "CME-Application-Vendor": application_vendor,
            "CME-Application-Version": application_version,
        }
        self._access_token: str | None = None
        self._token_expires_at = 0.0

    def _token(self) -> str:
        now = self.clock()
        if self._access_token and now < self._token_expires_at - 60:
            return self._access_token

        try:
            response = self.session.post(
                self.token_url,
                data={"grant_type": "client_credentials"},
                auth=(self.api_id, self.api_password),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = _payload_dict(response.json())
        except Exception as exc:
            status = _error_status(exc)
            raise CmeOptionsAnalyticsError(f"OAUTH_{status}") from None

        token = str(payload.get("access_token") or "").strip()
        try:
            lifetime = max(60, int(payload.get("expires_in") or 0))
        except (TypeError, ValueError):
            lifetime = 0
        if not token or lifetime <= 0:
            raise CmeOptionsAnalyticsError("OAUTH_RESPONSE_INVALID")

        self._access_token = token
        self._token_expires_at = now + lifetime
        return token

    def get_json(self, endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        allowed = {"products", "latest", "history"}
        if endpoint not in allowed:
            raise CmeOptionsAnalyticsError("UNSUPPORTED_ENDPOINT")
        try:
            response = self.session.get(
                f"{self.base_url}/{endpoint}",
                params=params or {},
                headers={
                    **self.application_headers,
                    "Authorization": f"Bearer {self._token()}",
                    "Accept": "application/json",
                },
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
        except CmeOptionsAnalyticsError:
            raise
        except Exception as exc:
            status = _error_status(exc)
            raise CmeOptionsAnalyticsError(f"API_{status}") from None

        if not isinstance(payload, dict):
            raise CmeOptionsAnalyticsError("API_RESPONSE_INVALID")
        return payload

    def get_all_pages(
        self,
        endpoint: str,
        params: dict[str, Any],
        *,
        max_pages: int = 20,
    ) -> list[dict[str, Any]]:
        """Fetch a bounded page sequence; accept CME cursor locations."""
        pages: list[dict[str, Any]] = []
        query = dict(params)
        for _ in range(max(1, min(20, int(max_pages)))):
            payload = self.get_json(endpoint, query)
            pages.append(payload)
            metadata = _payload_dict(payload.get("metadata"))
            cursor = (
                payload.get("nextPageCursor")
                or metadata.get("nextPageCursor")
                or _payload_dict(payload.get("paging")).get("nextPageCursor")
            )
            if not cursor:
                break
            query["nextPageCursor"] = str(cursor)
        return pages


def _extract_instruments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    value = payload.get("instrument")
    if value is None:
        value = payload.get("instruments")
    if value is None:
        data = _payload_dict(payload.get("data"))
        value = data.get("instrument") or data.get("instruments")
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _normalize_instrument(
    instrument: dict[str, Any],
    *,
    product_symbol: str,
    business_date: str | None,
    transact_time: str | None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    instrument_product = str(
        instrument.get("undlyProdCode")
        or instrument.get("prodCode")
        or ""
    ).upper()
    underlying_symbol = str(instrument.get("undlySym") or "")
    values = instrument.get("values")
    if not isinstance(values, list):
        values = []

    for value in values:
        if not isinstance(value, dict):
            continue
        option_symbol = str(value.get("globexSym") or "")
        put_call = str(value.get("putCallInd") or "").upper()
        if put_call not in {"C", "P"}:
            put_call = None
        rows.append({
            "product_symbol": product_symbol,
            "underlying_product_code": instrument_product,
            "underlying_symbol": underlying_symbol,
            "option_product_code": str(instrument.get("prodCode") or ""),
            "option_symbol": option_symbol,
            "exchange": str(instrument.get("exchMic") or ""),
            "exercise_style": instrument.get("exerStyle"),
            "business_date": business_date,
            "transact_time": transact_time,
            "underlying_price": _number(instrument.get("undlyPx")),
            "dte": _number(instrument.get("dte")),
            "strike": _number(value.get("strikePx")),
            "put_call": put_call,
            "option_status": value.get("optStat"),
            "moneyness": _number(value.get("moneyness")),
            "implied_vol": _number(value.get("impliedVol")),
            "implied_vol_bid": _number(value.get("impliedVolBid")),
            "implied_vol_ask": _number(value.get("impliedVolAsk")),
            "theoretical_price": _number(value.get("theoPx")),
            "delta": _number(value.get("delta")),
            "gamma": _number(value.get("gamma")),
            "theta": _number(value.get("theta")),
            "vega": _number(value.get("vega")),
            "rho": _number(value.get("rho")),
        })
    return rows


def normalize_cme_options_analytics(
    payloads: list[dict[str, Any]],
    product_symbols: tuple[str, ...] = ("SI", "CL"),
    *,
    max_rows_per_product: int = 2500,
) -> dict[str, dict[str, Any]]:
    """Normalize actual CME latest responses into independent SI/CL packets."""
    requested = tuple(get_cme_product(symbol)["symbol"] for symbol in product_symbols)
    output: dict[str, dict[str, Any]] = {
        symbol: {
            "source": "CME_OPTIONS_ANALYTICS_REST",
            "product_symbol": symbol,
            "status": "MISSING",
            "role": "SUPPLEMENTAL_OPTIONS_GREEKS_IV",
            "business_date": None,
            "source_timestamp": None,
            "timestamp_status": "MISSING",
            "contract_count": 0,
            "option_row_count": 0,
            "two_sided_row_count": 0,
            "rows": [],
            "rows_truncated": False,
        }
        for symbol in requested
    }

    for payload in payloads:
        business_date = _business_date(payload.get("businessDt"))
        transact_time = _timestamp(payload.get("transactTime"))
        for instrument in _extract_instruments(payload):
            underlying = str(
                instrument.get("undlyProdCode")
                or instrument.get("prodCode")
                or ""
            ).upper()
            if underlying not in output:
                continue
            packet = output[underlying]
            packet["business_date"] = business_date or packet["business_date"]
            packet["source_timestamp"] = transact_time or packet["source_timestamp"]
            rows = _normalize_instrument(
                instrument,
                product_symbol=underlying,
                business_date=business_date,
                transact_time=transact_time,
            )
            if rows:
                remaining = max(0, int(max_rows_per_product) - len(packet["rows"]))
                packet["contract_count"] += 1
                packet["rows"].extend(rows[:remaining])
                if len(rows) > remaining:
                    packet["rows_truncated"] = True

    for symbol, packet in output.items():
        rows = packet["rows"]
        packet["option_row_count"] = len(rows)
        packet["two_sided_row_count"] = sum(
            row["implied_vol_bid"] is not None
            and row["implied_vol_ask"] is not None
            for row in rows
        )
        if packet["source_timestamp"]:
            packet["timestamp_status"] = "VERIFIED"
        elif packet["business_date"]:
            packet["timestamp_status"] = "DATE_ONLY"
        if rows:
            packet["status"] = "PARTIAL" if packet["rows_truncated"] else "OK"
        packet["data_cadence"] = "FIVE_MINUTE_SNAPSHOT"
        packet["strike_count"] = len({row["strike"] for row in rows if row["strike"] is not None})
        packet["call_count"] = sum(row["put_call"] == "C" for row in rows)
        packet["put_count"] = sum(row["put_call"] == "P" for row in rows)
        packet["greek_coverage"] = {
            name: sum(row[name] is not None for row in rows)
            for name in ("implied_vol", "delta", "gamma", "theta", "vega", "rho")
        }
    return output



def _extract_product_codes(value: Any) -> set[str]:
    """Collect product symbols from the CME /products nested response."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"sym", "symbol", "prodCode", "productCode", "undlyProdCode"}:
                if isinstance(item, str):
                    found.add(item.upper())
                elif isinstance(item, list):
                    for child in item:
                        found.update(_extract_product_codes(child))
                elif isinstance(item, dict):
                    found.update(_extract_product_codes(item))
            else:
                found.update(_extract_product_codes(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_extract_product_codes(item))
    return found



def fetch_cme_options_analytics(
    *,
    product_symbols: tuple[str, ...] = ("SI", "CL"),
    api_id: str | None = None,
    api_password: str | None = None,
    session: Any | None = None,
    max_pages: int = 5,
    max_rows_per_product: int = 2500,
) -> dict[str, Any]:
    """Fetch entitled latest options Greeks/IV; never fabricate absent values."""
    requested = tuple(get_cme_product(symbol)["symbol"] for symbol in product_symbols)
    credentials_id = api_id if api_id is not None else os.environ.get("CME_OAUTH_API_ID", "")
    credentials_password = api_password if api_password is not None else os.environ.get("CME_OAUTH_API_PASSWORD", "")
    if not credentials_id or not credentials_password:
        return {
            "source": "CME_OPTIONS_ANALYTICS_REST",
            "status": "CONFIG_MISSING",
            "products": {
                symbol: {"status": "CONFIG_MISSING", "product_symbol": symbol}
                for symbol in requested
            },
        }

    try:
        client = CmeOptionsAnalyticsClient(
            api_id=credentials_id,
            api_password=credentials_password,
            session=session,
        )
        # The products endpoint is entitlement-filtered by CME. Keep its
        # response separately so operators can distinguish entitlement from
        # an empty market snapshot.
        entitled_pages = client.get_all_pages(
            "products",
            {"undlyProductCodes": ",".join(requested), "pageSize": 2000},
            max_pages=max_pages,
        )
        latest_pages = client.get_all_pages(
            "latest",
            {"undlyProductCodes": ",".join(requested), "pageSize": 2000},
            max_pages=max_pages,
        )
        products = normalize_cme_options_analytics(
            latest_pages,
            requested,
            max_rows_per_product=max_rows_per_product,
        )
        entitled_symbols: set[str] = set()
        for page in entitled_pages:
            entitled_symbols.update(_extract_product_codes(page).intersection(requested))
        for symbol, packet in products.items():
            # If CME returned option records, entitlement is proven by data.
            if packet["option_row_count"] > 0:
                packet["entitlement_status"] = "CONFIRMED_BY_DATA"
            elif symbol in entitled_symbols:
                packet["entitlement_status"] = "ENTITLED_NO_CURRENT_DATA"
            elif entitled_symbols:
                packet["entitlement_status"] = "NOT_LISTED"
            else:
                packet["entitlement_status"] = "UNKNOWN"
        product_statuses = [packet["status"] for packet in products.values()]
        if product_statuses and all(value == "OK" for value in product_statuses):
            overall_status = "OK"
        elif any(value in {"OK", "PARTIAL"} for value in product_statuses):
            overall_status = "PARTIAL"
        else:
            overall_status = "NO_DATA"
        return {
            "source": "CME_OPTIONS_ANALYTICS_REST",
            "status": overall_status,
            "products": products,
            "entitlement_response_pages": len(entitled_pages),
            "latest_response_pages": len(latest_pages),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "data_cadence": "FIVE_MINUTE_SNAPSHOT",
            "role": "SUPPLEMENTAL_OPTIONS_GREEKS_IV",
            "data_limitations": [
                "OPTIONS_GREEKS_AND_IV_ONLY",
                "NO_OPTIONS_OPEN_INTEREST",
                "NO_OPTIONS_VOLUME",
                "NO_OPTIONS_SETTLEMENT",
            ],
        }
    except Exception as exc:
        status = _error_status(exc)
        return {
            "source": "CME_OPTIONS_ANALYTICS_REST",
            "status": status,
            "error": type(exc).__name__,
            "products": {
                symbol: {"status": status, "product_symbol": symbol}
                for symbol in requested
            },
        }


def enrich_parsed_with_cme_options_analytics(parsed: dict[str, Any]) -> dict[str, Any]:
    """Add optional CME Greeks/IV snapshots to supplemental cross-asset state."""
    raw = parsed.setdefault("raw_series", {})
    raw["cme_options_analytics"] = fetch_cme_options_analytics()
    return parsed


__all__ = [
    "CME_OAUTH_TOKEN_URL",
    "CME_OPTIONS_ANALYTICS_BASE_URL",
    "CmeOptionsAnalyticsClient",
    "CmeOptionsAnalyticsError",
    "enrich_parsed_with_cme_options_analytics",
    "fetch_cme_options_analytics",
    "normalize_cme_options_analytics",
]
