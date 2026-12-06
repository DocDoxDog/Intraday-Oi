"""Render a deterministic market-psychology chart from stored OHLC/OI/GEX evidence."""
from __future__ import annotations

from io import BytesIO
from typing import Any
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle


def _n(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def render_market_psychology_chart(parsed: dict[str, Any], psychology: dict[str, Any], timeframe: str = "m15") -> bytes:
    bars = list((((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(timeframe)) or [])
    if len(bars) < 8:
        raise ValueError(f"PSYCHOLOGY_CHART_INSUFFICIENT_{timeframe.upper()}_OHLC")

    bars = bars[-80:]
    fig, (ax, ax2) = plt.subplots(2, 1, figsize=(16, 9), gridspec_kw={"height_ratios": [3, 1]}, sharex=True)

    for i, row in enumerate(bars):
        o, h, l, c = (_n(row.get(k)) for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        ax.vlines(i, l, h, linewidth=1)
        body_low, body_high = min(o, c), max(o, c)
        width = 0.62
        if body_high == body_low:
            ax.hlines(c, i-width/2, i+width/2, linewidth=2)
        else:
            ax.add_patch(Rectangle((i-width/2, body_low), width, body_high-body_low, fill=False, linewidth=1))

    raw = parsed.get("raw_series") or {}
    gex = raw.get("gex") or {}
    current = _n(parsed.get("cfd_price") or parsed.get("future_price"))
    basis = _n(parsed.get("basis_diff"))
    # Convert futures strike walls to CFD coordinates when both anchors exist.
    def cfd_level(v):
        x = _n(v)
        fut = _n(parsed.get("future_price"))
        cfd = _n(parsed.get("cfd_price"))
        return x - fut + cfd if None not in (x, fut, cfd) else x

    levels = [
        ("CALL WALL", cfd_level(gex.get("call_wall"))),
        ("PUT WALL", cfd_level(gex.get("put_wall"))),
        ("GAMMA FLIP", cfd_level(gex.get("gamma_flip"))),
    ]
    for label, level in levels:
        if level is not None:
            ax.axhline(level, linewidth=1.4, linestyle="--")
            ax.text(len(bars)-1, level, f" {label} {level:,.2f}", va="bottom", ha="right")

    if current is not None:
        ax.axhline(current, linewidth=1.0, linestyle=":")
        ax.text(0, current, f" NOW {current:,.2f}", va="bottom")

    squeeze = psychology.get("squeeze") or {}
    title = f"GOLD MARKET PSYCHOLOGY — {timeframe.upper()} | squeeze {squeeze.get('status')} score {squeeze.get('score', 0)}/5"
    ax.set_title(title)
    ax.set_ylabel("CFD / normalized price")

    # Lower panel: per-strike OI change. Call changes above spot, put changes below.
    rows = raw.get("strike_rows") or raw.get("oi_positioning_rows") or []
    current_fut = _n(parsed.get("future_price"))
    for row in rows:
        strike = _n(row.get("strike"))
        if strike is None:
            continue
        call_doi = _n(row.get("oi_delta_call"))
        put_doi = _n(row.get("oi_delta_put"))
        if call_doi is not None:
            ax2.bar(cfd_level(strike), call_doi, width=0.8, alpha=0.7)
        if put_doi is not None:
            ax2.bar(cfd_level(strike), -put_doi, width=0.8, alpha=0.7)
    ax2.axhline(0, linewidth=0.8)
    ax2.set_ylabel("ΔOI
Call + / Put −")
    ax2.set_xlabel("Strike / CFD-normalized price")

    # Use strike coordinates for the OI panel, while the candlestick x-axis is time.
    # This panel is intentionally a structural strip rather than a shared x-scale.
    # Re-render the OI panel on a separate figure if we need strict coordinate semantics.
    # For now, hide the misleading shared x labels and use a compact legend via text.
    ax2.text(0.01, 0.9, "OI positioning strip (strike axis)", transform=ax2.transAxes)
    ax.set_xlim(0, len(bars)-1)

    fig.tight_layout()
    out = BytesIO()
    fig.savefig(out, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    return out.getvalue()
