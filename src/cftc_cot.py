"""Read-only client for the CFTC Disaggregated Combined COT dataset."""
from __future__ import annotations

import os
import re
from typing import Any

import requests

CFTC_DATASET_URL = "https://publicreporting.cftc.gov/resource/kh3c-gbw2.json"

# Field names are taken from the dataset metadata. CFTC's published names
# include legacy spelling/underscore variants; do not silently rename them.
COT_FIELDS = (
    "market_and_exchange_names",
    "report_date_as_yyyy_mm_dd",
    "contract_market_name",
    "open_interest_all",
    "prod_merc_positions_long",
    "prod_merc_positions_short",
    "swap_positions_long_all",
    "swap__positions_short_all",
    "m_money_positions_long_all",
    "m_money_positions_short_all",
    "m_money_positions_spread",
    "other_rept_positions_long",
    "other_rept_positions_short",
    "tot_rept_positions_long_all",
    "tot_rept_positions_short",
    "nonrept_positions_long_all",
    "nonrept_positions_short_all",
    "change_in_open_interest_all",
    "change_in_m_money_long_all",
    "change_in_m_money_short_all",
    "pct_of_oi_m_money_long_all",
    "pct_of_oi_m_money_short_all",
)


class CFTCError(RuntimeError):
    """Sanitized CFTC query error; does not include response bodies or tokens."""


def fetch_cot_rows(
    *,
    market_contains: str = "GOLD",
    limit: int = 3,
    app_token: str | None = None,
    session: Any = requests,
    timeout: tuple[int, int] = (8, 30),
) -> list[dict[str, Any]]:
    """Fetch a small recent COT sample by market label from the official API.

    The CFTC report is weekly. This function returns reported positions as
    published and does not infer intraday or daily positioning.
    """
    if not 1 <= int(limit) <= 100:
        raise ValueError("limit must be between 1 and 100")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,39}", market_contains):
        raise ValueError("market_contains may contain only letters, digits, spaces, _ and -")

    params = {
        "$select": ",".join(COT_FIELDS),
        "$where": f"contract_market_name like '%{market_contains}%'",
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": str(int(limit)),
    }
    headers = {"User-Agent": "Intraday-Oi-CFTC-COT-Probe/1.0"}
    token = app_token if app_token is not None else os.getenv("CFTC_APP_TOKEN")
    if token:
        headers["X-App-Token"] = token

    try:
        response = session.get(
            CFTC_DATASET_URL,
            params=params,
            headers=headers,
            timeout=timeout,
        )
        response.raise_for_status()
        rows = response.json()
    except requests.RequestException as exc:
        raise CFTCError(f"CFTC_COT_HTTP_{getattr(exc.response, 'status_code', 'ERROR')}") from None
    except (ValueError, TypeError):
        raise CFTCError("CFTC_COT_INVALID_RESPONSE") from None

    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise CFTCError("CFTC_COT_UNEXPECTED_RESPONSE_SHAPE")
    return rows
