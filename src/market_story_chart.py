"""Desk-note market story chart: M5/M15 price journey + OI activity + gamma walls."""

from __future__ import annotations

from io import BytesIO
from typing import Any

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle


def _n(v):
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def _bars(parsed, timeframe="m15", limit=72):
    bars = list((((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(timeframe)) or [])
    return bars[-limit:]


def _draw_candles(ax, bars):
    width = 0.62
    for i, bar in enumerate(bars):
        o, h, l, c = map(_n, (bar.get("open"), bar.get("high"), bar.get("low"), bar.get("close")))
        if None in (o, h, l, c):
            continue
        up = c >= o
        body_low, body_high = min(o, c), max(o, c)
        edge = "#1f2937"
        face = "#111827" if up else "#ffffff"
        ax.vlines(i, l, h, linewidth=1.0, color=edge, alpha=0.9)
        height = max(body_high - body_low, 0.02)
        ax.add_patch(
            Rectangle(
                (i - width / 2, body_low),
                width,
                height,
                linewidth=0.7,
                edgecolor=edge,
                facecolor=face,
                zorder=3,
            )
        )


def _oi_rows(parsed):
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or raw.get("oi_positioning_rows") or []
    basis = _n(parsed.get("basis_diff"))
    out = []
    for row in rows:
        strike = _n(row.get("strike_cfd"))
        if strike is None:
            raw_strike = _n(row.get("strike"))
            strike = raw_strike - basis if raw_strike is not None and basis is not None else raw_strike
        call = row.get("oi_delta_call")
        if call is None:
            call = row.get("oiCallChange")
        put = row.get("oi_delta_put")
        if put is None:
            put = row.get("oiPutChange")
        call, put = _n(call), _n(put)
        if strike is None or (call is None and put is None):
            continue
        out.append((strike, call or 0.0, put or 0.0))
    out.sort(key=lambda x: x[0])
    return out


def render_market_story_chart(parsed: dict[str, Any]) -> bytes:
    bars = _bars(parsed, "m15", 72)
    if len(bars) < 3:
        bars = _bars(parsed, "m5", 72)

    psychology = (parsed.get("raw_series") or {}).get("market_psychology") or {}
    walls = psychology.get("walls") or {}
    squeeze = psychology.get("squeeze") or {}
    events = psychology.get("wall_events") or []
    structure = psychology.get("structure_events") or []
    positioning = psychology.get("positioning_events") or []

    current = _n(parsed.get("cfd_price"))
    if current is None:
        current = _n(parsed.get("future_price"))

    fig = plt.figure(figsize=(15, 9.2), facecolor="white")
    gs = fig.add_gridspec(1, 5, width_ratios=[3.0, 1.05, 0.18, 1.25, 0.22], wspace=0.04)
    ax = fig.add_subplot(gs[0, 0:2])
    oi = fig.add_subplot(gs[0, 3], sharey=ax)

    for axis in (ax, oi):
        axis.set_facecolor("white")
        axis.spines["top"].set_visible(False)
        axis.spines["right"].set_visible(False)
        axis.spines["left"].set_color("#d1d5db")
        axis.spines["bottom"].set_color("#d1d5db")
        axis.grid(axis="y", alpha=0.12, linewidth=0.6)

    if bars:
        _draw_candles(ax, bars)
        closes = [_n(x.get("close")) for x in bars]
        closes = [x for x in closes if x is not None]
        price_low = min(
            [_n(x.get("low")) for x in bars if _n(x.get("low")) is not None] + [current or closes[-1]]
        )
        price_high = max(
            [_n(x.get("high")) for x in bars if _n(x.get("high")) is not None] + [current or closes[-1]]
        )
        observed_span = price_high - price_low
        if observed_span < 80:
            pad = 40
        else:
            pad = max(10, observed_span * 0.08)
        ax.set_ylim(price_low - pad, price_high + pad)

        # Event markers are kept on the price path; the text is intentionally
        # short so the image remains a chart, not an AI-generated essay.
        for event in events[-8:]:
            label = str(event.get("reaction") or event.get("wall") or "WALL")
            try:
                idx = next(
                    i for i, b in enumerate(bars)
                    if (b.get("bar_time") or b.get("datetime")) == event.get("time")
                )
            except StopIteration:
                continue
            level = _n(event.get("level"))
            if level is None:
                continue
            marker = "●" if "ACCEPT" in label else "×"
            ax.annotate(
                marker,
                (idx, level),
                xytext=(0, 10),
                textcoords="offset points",
                ha="center",
                fontsize=13,
                fontweight="bold",
                color="#111827",
            )

        for se in structure[-5:]:
            if se.get("event") == "LIQUIDITY_SWEEP":
                ax.text(
                    len(bars) - 1,
                    price_low + (price_high - price_low) * 0.06,
                    "SWEEP",
                    ha="right",
                    fontsize=8,
                    fontweight="bold",
                    color="#6b7280",
                )

        levels = [
            ("CALL WALL", _n(walls.get("call_wall")), "#b45309"),
            ("PUT WALL", _n(walls.get("put_wall")), "#2563eb"),
            ("GAMMA FLIP", _n(walls.get("gamma_flip")), "#6b7280"),
        ]
        for label, level, color in levels:
            if level is not None and ax.get_ylim()[0] <= level <= ax.get_ylim()[1]:
                ax.axhline(level, color=color, linewidth=1.1, linestyle="--", alpha=0.85)
                ax.text(
                    len(bars) - 0.5,
                    level,
                    f"  {label} {level:,.2f}",
                    va="center",
                    fontsize=8.2,
                    color=color,
                    backgroundcolor="white",
                )

        if current is not None:
            ax.axhline(current, color="#111827", linewidth=1.2)
            ax.text(
                len(bars) - 0.5,
                current,
                f"  CFD {current:,.2f}",
                va="center",
                fontsize=8.5,
                color="#111827",
                fontweight="bold",
                backgroundcolor="white",
            )

        ax.set_xlim(-1, len(bars) + 1)
        ax.set_xticks(range(0, len(bars), max(1, len(bars) // 7)))
        ax.set_xticklabels(
            [
                str(bars[i].get("bar_time") or bars[i].get("datetime") or "")[11:16]
                for i in range(0, len(bars), max(1, len(bars) // 7))
            ],
            fontsize=8,
        )

    rows = _oi_rows(parsed)
    if rows:
        strikes = [x[0] for x in rows]
        call = [x[1] for x in rows]
        put = [x[2] for x in rows]
        scale = max([abs(x) for x in call + put] + [1.0])
        normalized_call = [x / scale for x in call]
        normalized_put = [-x / scale for x in put]
        oi.barh(strikes, normalized_call, height=max(0.7, (strikes[1] - strikes[0]) * 0.55 if len(strikes) > 1 else 1.8), color="#111827", alpha=0.78, label="CALL ΔOI")
        oi.barh(strikes, normalized_put, height=max(0.7, (strikes[1] - strikes[0]) * 0.55 if len(strikes) > 1 else 1.8), color="#d1d5db", alpha=0.95, label="PUT ΔOI")
        oi.axvline(0, color="#9ca3af", linewidth=0.8)
        oi.set_xlim(-1.05, 1.05)
        oi.set_xlabel("ΔOI (normalized)", fontsize=8)
        oi.tick_params(axis="y", labelleft=False)
        oi.tick_params(axis="x", labelsize=7)
        for level in (_n(walls.get("call_wall")), _n(walls.get("put_wall")), _n(walls.get("gamma_flip"))):
            if level is not None:
                oi.axhline(level, color="#9ca3af", linewidth=0.6, linestyle=":")

    title = "GOLD MARKET — PRICE JOURNEY / POSITIONING"
    subtitle = (
        f"CFD {current:,.2f}" if current is not None else "CFD UNKNOWN"
    )
    subtitle += f"  |  SQUEEZE {squeeze.get('status', 'UNKNOWN')} {squeeze.get('score', 0)}/5"
    ax.set_title(title, loc="left", fontsize=15, fontweight="bold", pad=12)
    ax.text(0, 1.01, subtitle, transform=ax.transAxes, fontsize=9, color="#6b7280", va="bottom")

    legend = [
        Line2D([0], [0], color="#b45309", linestyle="--", linewidth=1.1, label="Call Wall"),
        Line2D([0], [0], color="#2563eb", linestyle="--", linewidth=1.1, label="Put Wall"),
        Line2D([0], [0], color="#6b7280", linestyle="--", linewidth=1.1, label="Gamma Flip"),
        Line2D([0], [0], color="#111827", linewidth=1.2, label="CFD"),
    ]
    ax.legend(handles=legend, loc="upper left", frameon=False, ncol=2, fontsize=8)

    if positioning:
        top = positioning[:3]
        side = " | ".join(
            f"{x['side']} {x['strike']:,.2f} {x['delta_oi']:+,.0f}"
            for x in top
            if x.get("strike") is not None
        )
        if side:
            fig.text(0.84, 0.03, side[:75], ha="right", fontsize=7.5, color="#6b7280")

    fig.subplots_adjust(left=0.06, right=0.98, top=0.92, bottom=0.10)
    out = BytesIO()
    fig.savefig(out, format="png", dpi=170, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out.getvalue()
