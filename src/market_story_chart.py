"""Customer-facing desk chart.

The previous implementation was a white two-panel analysis chart. That was
useful for debugging psychology logic but visually inconsistent with the rest
of the Gold terminal.

The production image now uses the same dark TradingView/terminal language as
the existing volatility profile:
- one shared CFD price axis;
- candlesticks;
- SD bands;
- Call/Put/Gamma structural levels;
- right-side Call/Put OI ladder;
- CFD/Futures/Basis/IV/DTE header;
- no narrative text inside the chart.

Psychology remains a data layer in raw_series.market_psychology and is used by
the analyst/trade-plan engines rather than being painted as clutter onto the
customer image.
"""

from __future__ import annotations

from typing import Any

from src.volatility_profile_chart import render_volatility_profile


def render_market_story_chart(parsed: dict[str, Any]) -> bytes:
    """Render the production Gold desk chart.

    H1 is intentionally the default customer view: it gives enough history
    to show the price journey while the right-side OI ladder supplies the
    intraday options structure. The underlying psychology packet is not
    discarded; it stays in the machine-readable payload.
    """

    return render_volatility_profile(
        parsed,
        timeframe="h1",
        sd_window=24,
        width=2560,
        height=1440,
        dpi=160,
    )


__all__ = ["render_market_story_chart"]
