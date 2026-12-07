"""Trading-desk market story chart: price journey + options positioning.

Design goals:
- Main panel is a readable M5/M15 price journey, not an infographic.
- Options panel mirrors Call/Put ΔOI around the same CFD strike axis.
- Walls are shown as zones, with interaction markers instead of long prose.
- The chart remains useful when Supabase/history is degraded.
"""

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


def _bars(parsed: dict[str, Any], timeframe: str = "m15", limit: int = 72):
    bars = list((((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(timeframe)) or [])
    return bars[-limit:]


def _time_label(bar: dict[str, Any]) -> str:
    raw = str(bar.get("bar_time") or bar.get("datetime") or "")
    return raw[11:16] if len(raw) >= 16 else raw[-5:]


def _draw_candles(ax, bars: list[dict[str, Any]]) -> None:
    width = 0.58
    for i, bar in enumerate(bars):
        o, h, l, c = (_n(bar.get(k)) for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        up = c >= o
        body_low, body_high = min(o, c), max(o, c)
        edge = "#111827"
        face = "#111827" if up else "white"
        ax.vlines(i, l, h, linewidth=0.9, color=edge, alpha=0.9, zorder=2)
        ax.add_patch(
            Rectangle(
                (i - width / 2, body_low),
                width,
                max(body_high - body_low, 0.03),
                linewidth=0.7,
                edgecolor=edge,
                facecolor=face,
                zorder=3,
            )
        )


def _oi_rows(parsed: dict[str, Any]) -> list[tuple[float, float, float]]:
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or raw.get("oi_positioning_rows") or []
    basis = _n(parsed.get("basis_diff"))
    out: list[tuple[float, float, float]] = []

    for row in rows:
        strike = _n(row.get("strike_cfd"))
        if strike is None:
            raw_strike = _n(row.get("strike"))
            strike = raw_strike - basis if raw_strike is not None and basis is not None else raw_strike

        call = _n(row.get("oi_delta_call"))
        if call is None:
            call = _n(row.get("oiCallChange"))
        put = _n(row.get("oi_delta_put"))
        if put is None:
            put = _n(row.get("oiPutChange"))

        if strike is not None and (call is not None or put is not None):
            out.append((strike, call or 0.0, put or 0.0))

    return sorted(out, key=lambda x: x[0])


def _nearest_level(level: float | None, price: float | None) -> float | None:
    if level is None or price is None:
        return None
    return abs(level - price)


def _price_window(
    bars: list[dict[str, Any]],
    current: float | None,
    wall_levels: list[float],
) -> tuple[float, float]:
    lows = [_n(b.get("low")) for b in bars]
    highs = [_n(b.get("high")) for b in bars]
    values = [x for x in lows + highs if x is not None]
    values += [x for x in wall_levels if x is not None]
    if current is not None:
        values.append(current)

    if not values:
        return 3500.0, 3800.0

    low, high = min(values), max(values)
    span = max(high - low, 1.0)

    # Keep enough vertical breathing room for a desk-style chart.  If the
    # observed move is tiny, do not zoom so hard that walls overlap the candles.
    target_span = min(320.0, max(180.0, span * 1.12))
    center = current if current is not None else (low + high) / 2
    lo = center - target_span / 2
    hi = center + target_span / 2

    # Never crop an observed wall/candle extreme.
    lo = min(lo, low - max(8.0, span * 0.04))
    hi = max(hi, high + max(8.0, span * 0.04))
    return lo, hi


def _wall_style(name: str) -> tuple[str, str, str]:
    name = name.upper()
    if name == "CALL WALL":
        return "#b45309", "#fff7ed", "CALL WALL"
    if name == "PUT WALL":
        return "#2563eb", "#eff6ff", "PUT WALL"
    return "#6b7280", "#f3f4f6", "GAMMA FLIP"


def render_market_story_chart(parsed: dict[str, Any]) -> bytes:
    bars = _bars(parsed, "m15", 72)
    timeframe = "M15"
    if len(bars) < 3:
        bars = _bars(parsed, "m5", 72)
        timeframe = "M5"

    raw = parsed.get("raw_series") or {}
    psychology = raw.get("market_psychology") or {}
    walls = psychology.get("walls") or {}
    squeeze = psychology.get("squeeze") or {}
    events = psychology.get("wall_events") or []
    structure = psychology.get("structure_events") or []
    positioning = psychology.get("positioning_events") or []

    current = _n(parsed.get("cfd_price"))
    if current is None:
        current = _n(parsed.get("future_price"))

    call_wall = _n(walls.get("call_wall"))
    put_wall = _n(walls.get("put_wall"))
    gamma_flip = _n(walls.get("gamma_flip"))
    wall_levels = [x for x in (call_wall, put_wall, gamma_flip) if x is not None]

    fig = plt.figure(figsize=(16.5, 9.5), facecolor="white")
    gs = fig.add_gridspec(
        1, 100,
        width_ratios=[1] * 76 + [0.25] * 3 + [1] * 21,
        wspace=0.0,
    )
    ax = fig.add_subplot(gs[0, :76])
    oi = fig.add_subplot(gs[0, 79:], sharey=ax)

    for axis in (ax, oi):
        axis.set_facecolor("white")
        axis.spines["top"].set_visible(False)
        axis.spines["right"].set_visible(False)
        axis.spines["left"].set_color("#d1d5db")
        axis.spines["bottom"].set_color("#d1d5db")
        axis.tick_params(colors="#4b5563", labelsize=8)
        axis.grid(axis="y", alpha=0.10, linewidth=0.6)

    if bars:
        _draw_candles(ax, bars)
        low, high = _price_window(bars, current, wall_levels)
        ax.set_ylim(low, high)
        ax.set_xlim(-1.5, len(bars) + 2.5)

        # Soft wall zones: visually stronger than a single line, but still
        # restrained so the price path remains the dominant object.
        zone_half_width = 3.0
        for name, level in (
            ("CALL WALL", call_wall),
            ("PUT WALL", put_wall),
            ("GAMMA FLIP", gamma_flip),
        ):
            if level is None or not (low <= level <= high):
                continue
            line, fill, label = _wall_style(name)
            ax.axhspan(level - zone_half_width, level + zone_half_width, color=fill, alpha=0.65, zorder=0)
            ax.axhline(level, color=line, linewidth=1.25, linestyle="--", alpha=0.95, zorder=1)
            ax.text(
                len(bars) + 1.8, level,
                f"{label}  {level:,.2f}",
                va="center", ha="right", fontsize=8.5,
                color=line, fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.18", facecolor="white", edgecolor="none", alpha=0.88),
                clip_on=False,
            )

        if current is not None:
            ax.axhline(current, color="#111827", linewidth=1.35, zorder=4)
            ax.text(
                len(bars) + 1.8, current,
                f"CFD  {current:,.2f}",
                va="center", ha="right", fontsize=9,
                color="#111827", fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.18", facecolor="white", edgecolor="#111827", linewidth=0.5),
                clip_on=False,
            )

        # Mark only the latest meaningful wall reactions.  ACCEPT = filled
        # marker; REJECT = x.  This is an observed reaction, not hidden intent.
        matched = 0
        for event in reversed(events):
            if matched >= 7:
                break
            level = _n(event.get("level"))
            if level is None:
                continue
            event_time = event.get("time")
            idx = next(
                (
                    i for i, bar in enumerate(bars)
                    if (bar.get("bar_time") or bar.get("datetime")) == event_time
                ),
                None,
            )
            if idx is None:
                continue
            reaction = str(event.get("reaction") or "").upper()
            marker = "o" if "ACCEPT" in reaction else "x"
            color = "#111827"
            ax.scatter(
                [idx], [level],
                s=42, marker=marker, color=color,
                facecolors=color if marker == "o" else "none",
                linewidths=1.5, zorder=6,
            )
            matched += 1

        # Latest liquidity sweep / BOS are shown as tiny execution markers.
        for se in structure[-8:]:
            event_name = str(se.get("event") or "").upper()
            if event_name not in {"LIQUIDITY_SWEEP", "BOS"}:
                continue
            level = _n(se.get("level") or se.get("price"))
            if level is None:
                continue
            event_time = se.get("time") or se.get("bar_time")
            idx = next(
                (
                    i for i, bar in enumerate(bars)
                    if (bar.get("bar_time") or bar.get("datetime")) == event_time
                ),
                None,
            )
            if idx is None:
                continue
            ax.scatter(
                [idx], [level],
                s=26, marker="^" if event_name == "BOS" else "v",
                color="#6b7280", zorder=6,
            )

        # Journey line makes the origin → current move obvious without
        # competing with the candlesticks.
        closes = [_n(b.get("close")) for b in bars]
        valid_closes = [x for x in closes if x is not None]
        if len(valid_closes) >= 2:
            first_idx = next(i for i, x in enumerate(closes) if x is not None)
            last_idx = max(i for i, x in enumerate(closes) if x is not None)
            ax.plot(
                [first_idx, last_idx],
                [closes[first_idx], closes[last_idx]],
                color="#9ca3af", linewidth=0.8, linestyle=":",
                zorder=1,
            )
            ax.scatter([first_idx], [closes[first_idx]], s=34, facecolor="white", edgecolor="#6b7280", zorder=6)
            ax.text(first_idx, closes[first_idx], "  ORIGIN", va="center", fontsize=7.5, color="#6b7280")

        tick_step = max(1, len(bars) // 8)
        tick_idx = list(range(0, len(bars), tick_step))
        if tick_idx[-1] != len(bars) - 1:
            tick_idx.append(len(bars) - 1)
        ax.set_xticks(tick_idx)
        ax.set_xticklabels([_time_label(bars[i]) for i in tick_idx], fontsize=8)

    rows = _oi_rows(parsed)
    if rows:
        # Only show the price-relevant strike window so the right side is not
        # compressed by distant expiries/strikes.
        visible = [
            row for row in rows
            if current is None or abs(row[0] - current) <= 150
        ]
        if len(visible) < 5:
            visible = rows[-min(len(rows), 25):]

        strikes = [x[0] for x in visible]
        call = [x[1] for x in visible]
        put = [x[2] for x in visible]
        scale = max([abs(x) for x in call + put] + [1.0])

        # Mirrored profile: Call ΔOI right, Put ΔOI left.
        call_norm = [max(0.0, x) / scale for x in call]
        put_norm = [min(0.0, x) / scale for x in put]
        spacing = min([strikes[i + 1] - strikes[i] for i in range(len(strikes) - 1) if strikes[i + 1] > strikes[i]] or [2.0])
        height = max(0.8, spacing * 0.62)

        oi.barh(strikes, call_norm, height=height, color="#111827", alpha=0.84)
        oi.barh(strikes, put_norm, height=height, color="#9ca3af", alpha=0.82)
        oi.axvline(0, color="#374151", linewidth=0.8)

        oi.set_xlim(-1.08, 1.08)
        oi.tick_params(axis="y", labelleft=False)
        oi.tick_params(axis="x", labelsize=7)
        oi.set_xlabel("PUT ΔOI   |   CALL ΔOI", fontsize=8, labelpad=7)

        for name, level in (
            ("CALL WALL", call_wall),
            ("PUT WALL", put_wall),
            ("GAMMA FLIP", gamma_flip),
        ):
            if level is None:
                continue
            line, _, _ = _wall_style(name)
            oi.axhline(level, color=line, linewidth=0.8, linestyle="--", alpha=0.75)

        # Label the largest local OI builds so the right panel answers
        # “where is the positioning?” at a glance.
        ranked = sorted(
            visible,
            key=lambda x: abs(x[1]) + abs(x[2]),
            reverse=True,
        )[:5]
        for strike, call_v, put_v in ranked:
            dominant = call_v if abs(call_v) >= abs(put_v) else put_v
            side = "C" if abs(call_v) >= abs(put_v) else "P"
            if dominant == 0:
                continue
            x = max(0.05, abs(dominant) / scale)
            oi.text(
                x if side == "C" else -x,
                strike,
                f" {side} {dominant:+,.0f}",
                va="center",
                ha="left" if side == "C" else "right",
                fontsize=6.8,
                color="#374151",
            )
    else:
        oi.text(0.5, 0.5, "ΔOI unavailable", transform=oi.transAxes, ha="center", va="center", fontsize=9, color="#9ca3af")
        oi.set_xlim(-1, 1)
        oi.tick_params(axis="y", labelleft=False)

    squeeze_status = str(squeeze.get("status") or "UNKNOWN").replace("_", " ")
    squeeze_score = squeeze.get("score", 0)
    state = str(psychology.get("state") or "OBSERVE").replace("_", " ")

    title = "GOLD MARKET — PRICE JOURNEY"
    ax.set_title(title, loc="left", fontsize=17, fontweight="bold", pad=16)
    ax.text(
        0.0, 1.012,
        f"{timeframe}  •  CFD {current:,.2f}" if current is not None else f"{timeframe}  •  CFD UNKNOWN",
        transform=ax.transAxes, fontsize=9.5, color="#6b7280", va="bottom",
    )
    ax.text(
        1.0, 1.012,
        f"{state}   |   SQUEEZE {squeeze_status} {squeeze_score}/5",
        transform=ax.transAxes, fontsize=8.8, color="#374151",
        va="bottom", ha="right",
    )

    legend = [
        Line2D([0], [0], color="#b45309", linestyle="--", linewidth=1.2, label="Call Wall"),
        Line2D([0], [0], color="#2563eb", linestyle="--", linewidth=1.2, label="Put Wall"),
        Line2D([0], [0], color="#6b7280", linestyle="--", linewidth=1.2, label="Gamma Flip"),
        Line2D([0], [0], marker="o", color="#111827", markerfacecolor="#111827", linewidth=0, label="Accept"),
        Line2D([0], [0], marker="x", color="#111827", linewidth=0, label="Reject"),
        Line2D([0], [0], marker="^", color="#6b7280", linewidth=0, label="BOS"),
        Line2D([0], [0], marker="v", color="#6b7280", linewidth=0, label="Sweep"),
    ]
    ax.legend(
        handles=legend, loc="upper left", bbox_to_anchor=(0, 0.985),
        frameon=False, ncol=4, fontsize=7.5, handlelength=1.6,
        columnspacing=1.0,
    )

    # Compact footer: the image tells a story without becoming a text report.
    if current is not None and rows:
        nearest_call = _nearest_level(call_wall, current)
        nearest_put = _nearest_level(put_wall, current)
        footer = (
            f"Wall distance  C {nearest_call:,.1f}" if nearest_call is not None else "Wall distance  C —"
        )
        footer += f"   |   P {nearest_put:,.1f}" if nearest_put is not None else "   |   P —"
        fig.text(0.055, 0.025, footer, fontsize=8, color="#6b7280")

    oi.set_title("OI POSITIONING", loc="left", fontsize=11, fontweight="bold", pad=16)
    oi.text(
        0.0, 1.012,
        "mirrored ΔOI • same CFD strike axis",
        transform=oi.transAxes, fontsize=7.5, color="#6b7280", va="bottom",
    )

    fig.subplots_adjust(left=0.045, right=0.965, top=0.91, bottom=0.085)
    out = BytesIO()
    fig.savefig(
        out,
        format="png",
        dpi=190,
        bbox_inches="tight",
        facecolor="white",
        pil_kwargs={"compress_level": 3},
    )
    plt.close(fig)
    return out.getvalue()
