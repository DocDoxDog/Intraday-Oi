"""Minimal SMC chart renderer. It draws only levels from the structure engine."""
from __future__ import annotations

from io import BytesIO
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.ticker import FuncFormatter, MultipleLocator

from src.smc_structure_engine import build_smc_structure, _rows

BG = "#0f141b"
PANEL = "#131a23"
GRID = "#27313d"
TEXT = "#edf2f7"
MUTED = "#8f9baa"
GREEN = "#4ade80"
RED = "#f87171"
GOLD = "#facc15"
CYAN = "#67e8f9"
PURPLE = "#c084fc"


def _fmt(value: Any) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "—"


def render_smc_chart_v2(parsed: dict[str, Any], timeframe: str = "m15") -> bytes:
    tf = str(timeframe or "m15").lower()
    rows = _rows(parsed, tf)[-115:]
    if len(rows) < 30:
        raise ValueError(f"SMC_{tf.upper()}_NOT_ENOUGH_CANDLES:{len(rows)}")
    structure = build_smc_structure(parsed, tf)
    if structure["status"] != "OK":
        raise ValueError(f"SMC_{tf.upper()}_INSUFFICIENT_STRUCTURE")

    quote = structure.get("current_quote") or rows[-1]["close"]
    low = min(x["low"] for x in rows)
    high = max(x["high"] for x in rows)
    span = max(high - low, 4.0)
    low = min(low, quote) - span * 0.08
    high = max(high, quote) + span * 0.10

    fig = plt.figure(figsize=(16, 9), dpi=180, facecolor=BG)
    ax = fig.add_axes([0.055, 0.12, 0.78, 0.76], facecolor=PANEL)
    side = fig.add_axes([0.85, 0.12, 0.12, 0.76], facecolor=BG, sharey=ax)
    ax.set_xlim(-2, len(rows) + 5)
    ax.set_ylim(low, high)
    ax.grid(axis="y", color=GRID, linewidth=0.55, alpha=0.5)
    ax.grid(axis="x", color=GRID, linewidth=0.3, alpha=0.12)
    ax.yaxis.set_major_locator(MultipleLocator(10.0))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
    ax.tick_params(axis="both", colors=MUTED, labelsize=8, left=True, labelleft=True)
    ax.yaxis.tick_left()
    for spine in ax.spines.values():
        spine.set_visible(False)
    for index, candle in enumerate(rows):
        color = GREEN if candle["close"] >= candle["open"] else RED
        ax.vlines(index, candle["low"], candle["high"], color=color, linewidth=1.0, zorder=3)
        body_low = min(candle["open"], candle["close"])
        body_height = max(abs(candle["close"] - candle["open"]), 0.05)
        ax.add_patch(Rectangle(
            (index - 0.31, body_low), 0.62, body_height,
            facecolor=color, edgecolor=color, linewidth=0.4, zorder=4,
        ))

    dealing = structure.get("dealing_range") or {}
    equilibrium = dealing.get("equilibrium")
    if equilibrium is not None:
        ax.axhline(equilibrium, color="#64748b", linewidth=0.85, linestyle=(0, (2, 5)), alpha=0.8)
        ax.text(0.01, equilibrium, f"EQ { _fmt(equilibrium) }",
                transform=ax.get_yaxis_transform(), color=MUTED, fontsize=7, va="bottom")

    # Primary layer: only the two latest confirmed external structure events.
    for event in structure.get("events", [])[-2:]:
        color = GREEN if event["direction"] == "BULLISH" else RED
        level = event["level"]
        ax.axhline(level, color=color, linewidth=1.35, linestyle=(0, (5, 3)), alpha=0.9)
        ax.annotate(
            f"{event['type']} { _fmt(level) }",
            (event["break_index"], level), xytext=(0, 9 if color == GREEN else -10),
            textcoords="offset points", color=color, fontsize=8, fontweight="bold",
            ha="center", va="bottom" if color == GREEN else "top",
            clip_on=True,
        )

    # Secondary layer: nearest active FVG and one active OB, no historical clutter.
    fvg = (structure.get("fvg") or [])[:1]
    for zone in fvg:
        color = GREEN if zone["side"] == "BULLISH" else RED
        left = max(0, zone["index"] - 2)
        ax.add_patch(Rectangle(
            (left, zone["low"]), max(1, len(rows) - left), zone["high"] - zone["low"],
            facecolor=color, edgecolor=color, linewidth=0.8, alpha=0.10, zorder=1,
        ))
        ax.text(left + 1, zone["high"], f"{zone['side']} FVG",
                color=color, fontsize=7, va="bottom")
    ob = (structure.get("order_blocks") or [])[:1]
    for zone in ob:
        color = GOLD if zone["side"] == "BULLISH" else PURPLE
        ax.add_patch(Rectangle(
            (max(0, zone["index"]), zone["low"]),
            max(1, len(rows) - max(0, zone["index"])),
            zone["high"] - zone["low"],
            facecolor=color, edgecolor=color, linewidth=0.8, alpha=0.08,
            linestyle=(0, (3, 3)), zorder=1,
        ))
        ax.text(max(0, zone["index"]), zone["high"], "ORDER BLOCK",
                color=color, fontsize=6.5, va="bottom")

    # Liquidity layer: at most one nearest pool on each side.
    pools = structure.get("liquidity_pools") or []
    for kind in ("BSL", "SSL"):
        candidates = [x for x in pools if x["side"] == kind and not x["swept"]]
        if not candidates:
            continue
        pool = candidates[0]
        color = GOLD if kind == "BSL" else CYAN
        ax.axhline(pool["level"], color=color, linewidth=0.9, linestyle=":", alpha=0.85)
        ax.text(0.99, pool["level"], f"{kind} { _fmt(pool['level']) }",
                transform=ax.get_yaxis_transform(), color=color, fontsize=7,
                ha="right", va="bottom")

    quote_status = str(structure.get("quote_status") or "LAST_AVAILABLE_BAR")
    quote_label = "LIVE" if quote_status == "LIVE" else "LAST AVAILABLE"
    quote_color = "#d7ff3f" if quote_status == "LIVE" else GOLD
    ax.axhline(quote, color=quote_color, linewidth=1.8, zorder=10)
    ax.text(0.01, quote, f"{quote_label} { _fmt(quote) }", transform=ax.get_yaxis_transform(),
            color=quote_color, fontsize=8, fontweight="bold", va="bottom",
            bbox={"facecolor": PANEL, "edgecolor": quote_color, "linewidth": 0.5, "pad": 2})

    bias = structure.get("structure_bias", "UNKNOWN")
    location = dealing.get("location", "UNKNOWN")
    ax.set_title(
        f"XAUUSD · {tf.upper()} · {quote_label} · STRUCTURE {bias} · {location}",
        color=TEXT, fontsize=13, fontweight="bold", loc="left", pad=14,
    )
    ax.text(
        0.0, -0.10,
        "PRIMARY  BOS/CHoCH close-break   |   SECONDARY  active FVG / OB   |   LIQUIDITY  nearest equal highs/lows",
        transform=ax.transAxes, color=MUTED, fontsize=8, va="top",
    )
    ax.text(
        1.0, 1.02,
        f"ATR14 {_fmt(structure.get('atr14'))}  ·  Confirmed pivots 4L/3R  ·  No wick-only BOS",
        transform=ax.transAxes, color=MUTED, fontsize=7.5, ha="right", va="bottom",
    )

    side.set_xlim(0, 1)
    side.set_ylim(low, high)
    side.axis("off")
    items = [
        ("STRUCTURE", bias, GREEN if bias == "BULLISH" else RED if bias == "BEARISH" else MUTED),
        ("RANGE", f"{_fmt(dealing.get('low'))} – {_fmt(dealing.get('high'))}", TEXT),
        ("POSITION", location, GOLD if location == "PREMIUM" else CYAN if location == "DISCOUNT" else MUTED),
        ("ACTIVE FVG", str(len(structure.get("fvg") or [])), TEXT),
        ("ACTIVE OB", str(len(structure.get("order_blocks") or [])), TEXT),
        ("LIQUIDITY POOLS", str(len([x for x in pools if not x["swept"]])), TEXT),
    ]
    for index, (label, value, color) in enumerate(items):
        y = 0.95 - index * 0.125
        side.text(0.03, y, label, transform=side.transAxes, color=MUTED, fontsize=7, va="top")
        side.text(0.03, y - 0.045, value, transform=side.transAxes, color=color,
                  fontsize=9 if index == 0 else 8, fontweight="bold", va="top")

    last_bar = structure.get("last_candle_at") or "TIME UNKNOWN"
    fig.text(0.055, 0.045, f"SMC STRUCTURE ENGINE v2 · Close-confirmed · source OHLC only · LAST BAR {last_bar}",
             color=MUTED, fontsize=7)
    output = BytesIO()
    fig.savefig(output, format="png", dpi=180, facecolor=BG, bbox_inches="tight")
    plt.close(fig)
    return output.getvalue()
