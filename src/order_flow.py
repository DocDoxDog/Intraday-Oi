"""Evidence-first order-flow and microstructure feature extraction.

The module is source-agnostic. It never invents trades/book observations.
"""
from __future__ import annotations
from typing import Any
import os

def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None

def _classify_trade(t: dict[str, Any]) -> tuple[str | None, float | None]:
    # Only an explicit aggressor label is accepted. A generic "side" field
    # may describe the buyer/seller of record rather than the initiator.
    side = str(t.get("aggressor_side") or "").upper()
    price = _num(t.get("price"))
    bid = _num(t.get("bid"))
    ask = _num(t.get("ask"))
    if side in {"BUY", "B"}:
        return "BUY", price
    if side in {"SELL", "S"}:
        return "SELL", price
    # Quote-test classification requires a complete, non-locked, non-crossed
    # two-sided quote. A one-sided or locked/crossed snapshot is ambiguous.
    if (
        price is not None
        and bid is not None
        and ask is not None
        and bid > 0
        and ask > bid
    ):
        if price >= ask:
            return "BUY", price
        if price <= bid:
            return "SELL", price
    return None, price

def _book_metrics(book: list[dict[str, Any]]) -> dict[str, Any]:
    if not book:
        return {"status": "UNKNOWN"}

    rows = [row for row in book if isinstance(row, dict)]
    if not rows:
        return {"status": "UNKNOWN"}

    # A usable Level-I snapshot needs both best prices and both displayed sizes.
    # Never mark a partial/malformed book as a valid bid/ask observation.
    row = rows[0]
    bid = _num(row.get("bid_size"))
    ask = _num(row.get("ask_size"))
    bid_px = _num(row.get("bid_price"))
    ask_px = _num(row.get("ask_price"))
    if (
        bid is None or ask is None or bid < 0 or ask < 0
        or bid_px is None or ask_px is None
        or bid_px <= 0 or ask_px <= 0
    ):
        return {"status": "UNKNOWN"}

    denom = bid + ask
    if denom <= 0:
        return {"status": "UNKNOWN"}
    imbalance = (bid - ask) / denom
    spread = ask_px - bid_px
    if spread < 0:
        return {"status": "CROSSED"}
    return {
        "status": "OK",
        "best_bid_depth": bid,
        "best_ask_depth": ask,
        "best_bid_price": bid_px,
        "best_ask_price": ask_px,
        "imbalance": round(imbalance, 6) if imbalance is not None else None,
        "spread": round(spread, 6),
        "quote_state": "CROSSED" if spread < 0 else "LOCKED" if spread == 0 else "NORMAL",
    }

def build_order_flow_context(trades: list[dict[str, Any]] | None = None,
                             book: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    trades = trades or []
    book = book or []
    classified = []
    for t in trades:
        if not isinstance(t, dict):
            continue
        side, price = _classify_trade(t)
        size = _num(t.get("size") if t.get("size") is not None else t.get("quantity"))
        if side and size is not None and size > 0:
            classified.append((side, price, size))
    if not trades and not book:
        return {
            "version": "order-flow-v1", "status": "UNKNOWN",
            "availability": "NOT_PROVIDED", "source_fields_used": [],
            "aggression": {}, "book": {}, "hypotheses": [],
            "limitations": ["No tick trades or order-book observations were supplied."]
        }

    buy = sum(x[2] for x in classified if x[0] == "BUY")
    sell = sum(x[2] for x in classified if x[0] == "SELL")
    delta = buy - sell if classified else None
    prices = [x[1] for x in classified if x[1] is not None]
    displacement = (max(prices) - min(prices)) if len(prices) >= 2 else None
    total = buy + sell if classified else None
    hypotheses = []
    if classified and total and displacement is not None:
        # Candidate only: low displacement relative to heavy aggression.
        # The ratio is intentionally exposed as derived evidence, not a signal score.
        max_disp = float(os.environ.get("ORDER_FLOW_ABSORPTION_MAX_DISPLACEMENT", "0.5"))
        min_trades = int(os.environ.get("ORDER_FLOW_ABSORPTION_MIN_TRADES", "5"))
        if len(classified) >= min_trades and abs(displacement) <= max_disp:
            hypotheses.append({
                "type": "ABSORPTION_CANDIDATE",
                "status": "CANDIDATE",
                "reason": "Aggressive classified volume coexists with limited observed price displacement.",
            })

    book_metrics = _book_metrics(book)
    return {
        "version": "order-flow-v1",
        "status": "OK" if classified or book_metrics.get("status") == "OK" else "UNKNOWN",
        "availability": "OBSERVED",
        "source_fields_used": sorted({
            key for t in trades if isinstance(t, dict) for key in t.keys()
            if key in {"aggressor_side","price","bid","ask","size","quantity"}
        }),
        "aggression": {
            "buy": buy if classified else None,
            "sell": sell if classified else None,
            "delta": delta,
            "trade_count": len(classified),
            "total": total,
            "price_displacement": displacement,
        },
        "book": book_metrics,
        "unclassified_trade_count": max(0, len([t for t in trades if isinstance(t, dict)]) - len(classified)),
        "hypotheses": hypotheses,
        "limitations": [
            "Aggressor classification falls back to quote test only when bid/ask are supplied.",
            "Absorption is a hypothesis and requires event-study validation before production use.",
            "No MBO queue inference is made without queue/order identifiers.",
        ],
    }
