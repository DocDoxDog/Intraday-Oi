"""Canonical CME futures product identities used by cross-asset collectors.

The user-facing aliases XAG and OIL resolve to exchange futures codes SI and CL.
These records are reference data only; they are not interchangeable with spot
CFD prices and must not enter the Gold execution/basis pipeline.
"""
from __future__ import annotations

import re
from typing import Any

CME_PRODUCTS: dict[str, dict[str, Any]] = {
    "GC": {
        "symbol": "GC",
        "aliases": ("GC", "GOLD", "XAU", "XAUUSD"),
        "name": "Gold",
        "asset_class": "METALS",
        "exchange": "COMEX",
        "contract_unit": "100 troy ounces",
        "price_unit": "USD per troy ounce",
        "quote_url": "https://www.cmegroup.com/markets/metals/precious/gold/quotes",
        "volume_oi_url": "https://www.cmegroup.com/markets/metals/precious/gold/volume",
        "settlement_cutoff_chicago_minutes": 12 * 60 + 30,
    },
    "SI": {
        "symbol": "SI",
        "aliases": ("SI", "SILVER", "XAG", "XAGUSD"),
        "name": "Silver",
        "asset_class": "METALS",
        "exchange": "COMEX",
        "contract_unit": "5,000 troy ounces",
        "price_unit": "USD per troy ounce",
        "quote_url": "https://www.cmegroup.com/markets/metals/precious/silver/quotes",
        "volume_oi_url": "https://www.cmegroup.com/markets/metals/precious/silver/volume",
        "settlement_cutoff_chicago_minutes": 12 * 60 + 25,
    },
    "CL": {
        "symbol": "CL",
        "aliases": ("CL", "OIL", "WTI", "WTICRUDE", "USOIL", "LIGHTSWEETCRUDE"),
        "name": "WTI Crude Oil",
        "asset_class": "ENERGY",
        "exchange": "NYMEX",
        "contract_unit": "1,000 barrels",
        "price_unit": "USD per barrel",
        "quote_url": "https://www.cmegroup.com/markets/energy/crude-oil/light-sweet-crude/quotes",
        "volume_oi_url": "https://www.cmegroup.com/markets/energy/crude-oil/light-sweet-crude/volume",
        "settlement_cutoff_chicago_minutes": 13 * 60 + 30,
    },
}

_ALIAS_TO_SYMBOL = {
    re.sub(r"[^A-Z0-9]", "", alias.upper()): symbol
    for symbol, product in CME_PRODUCTS.items()
    for alias in product["aliases"]
}


def normalize_cme_product_symbol(value: Any) -> str:
    """Resolve a user alias or CME product code to GC, SI, or CL."""
    normalized = re.sub(r"[^A-Z0-9]", "", str(value or "").upper())
    symbol = _ALIAS_TO_SYMBOL.get(normalized)
    if symbol is None:
        raise ValueError(f"UNSUPPORTED_CME_PRODUCT:{value}")
    return symbol


def get_cme_product(value: Any) -> dict[str, Any]:
    """Return a copy of the canonical product metadata for a supported alias."""
    symbol = normalize_cme_product_symbol(value)
    return dict(CME_PRODUCTS[symbol])


__all__ = ["CME_PRODUCTS", "get_cme_product", "normalize_cme_product_symbol"]
