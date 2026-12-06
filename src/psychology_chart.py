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
    """Create a compact desk chart: price path above, OI positioning below.

    The two panels intentionally use different x-axes: candle index is time,
    while the OI strip is strike/CFD price. Sharing x would create a visually
    convincing but mathematically incorrect chart.
    """
    bars = list((((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(timeframe)) or [])
    if len(bars) < 8:
        raise ValueError(f"PSYCHOLOGY_CHART_INSUFFICIENT_{timeframe.upper()}_OHLC")

    bars = bars[-80:]
    fig, (ax, ax2) = plt.subplots(
        2, 1, figsize=(16, 9), gridspec_kw={"height_ratios": [3, 1]}
    )

    for i, row in enumerate(bars):
        o, h, l, c = (_n(row.get(k)) for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        ax.vlines(i, l, h, linewidth=1)
        body_low, body_high = min(o, c), max(o, c)
        width = 0.62
        if body_high == body_low:
            ax.hlines(c, i - width / 2, i + width / 2, linewidth=2)
        else:
            ax.add_patch(
                Rectangle(
                    (i - width / 2, body_low),
                    width,
                    body_high - body_low,
                    fill=False,
                    linewidth=1,
                )
            )

    raw = parsed.get("raw_series") or {}
    gex = raw.get("gex") or {}
    current = _n(parsed.get("cfd_price") or parsed.get("future_price"))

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
            ax.text(
                len(bars) - 1,
                level,
                f" {label} {level:,.2f}",
                va="bottom",
                ha="right",
            )

    if current is not None:
        ax.axhline(current, linewidth=1.0, linestyle=":")
        ax.text(0, current, f" NOW {current:,.2f}", va="bottom")

    squeeze = psychology.get("squeeze") or {}
    dealer = psychology.get("dealer") or {}
    title = (
        f"GOLD MARKET PSYCHOLOGY — {timeframe.upper()} | "
        f"squeeze {squeeze.get('status')} {squeeze.get('score', 0)}/5 | "
        f"dealer {dealer.get('regime', 'UNKNOWN')}"
    )
    ax.set_title(title)
    ax.set_ylabel("CFD / normalized price")
    ax.set_xlim(0, len(bars) - 1)

    # Lower panel: strike-level positioning. Call ΔOI is positive; Put ΔOI
    # is plotted below zero. This is positioning, not traded volume.
    rows = raw.get("strike_rows") or raw.get("oi_positioning_rows") or []
    xs, call_values, put_values = [], [], []
    for row in rows:
        strike = cfd_level(row.get("strike"))
        if strike is None:
            continue
        call_doi = _n(row.get("oi_delta_call"))
        put_doi = _n(row.get("oi_delta_put"))
        if call_doi is None and put_doi is None:
            continue
        xs.append(strike)
        call_values.append(call_doi or 0.0)
        put_values.append(-(put_doi or 0.0))

    if xs:
        ax2.bar(xs, call_values, width=0.8, alpha=0.7, label="Call ΔOI")
        ax2.bar(xs, put_values, width=0.8, alpha=0.7, label="Put ΔOI")
        ax2.legend(loc="upper right", frameon=False)

    for label, level in levels:
        if level is not None:
            ax2.axvline(level, linewidth=1.0, linestyle="--")
            ax2.text(level, 0.96, label, transform=ax2.get_xaxis_transform(),
                     rotation=90, va="top", ha="right")

    ax2.axhline(0, linewidth=0.8)
    ax2.set_ylabel("ΔOI")
    ax2.set_xlabel("CFD-normalized strike")
    ax2.set_title(
        "Positioning: Call ΔOI above zero / Put ΔOI below zero — "
        "OI change does not reveal aggressor side"
    )

    fig.tight_layout()
    out = BytesIO()
    fig.savefig(out, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    return out.getvalue()
