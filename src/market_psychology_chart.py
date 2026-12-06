"""Customer image: M5 price journey + options positioning psychology."""
from __future__ import annotations

from io import BytesIO
from typing import Any

import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle


def _n(value: Any) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def _font() -> None:
    plt.rcParams["font.family"] = "DejaVu Sans"


def render_market_psychology_chart(
    parsed: dict[str, Any],
    psychology: dict[str, Any] | None = None,
    *,
    timeframe: str = "m5",
    limit: int = 72,
) -> bytes:
    _font()
    raw = parsed.get("raw_series") or {}
    psych = psychology or raw.get("multi_domain", {}).get("psychology") or {}
    journey = psych.get("price_journey") or {}
    positioning = psych.get("positioning") or {}
    bars = list(
        (((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(timeframe))
        or []
    )[-limit:]
    bars = [
        row
        for row in bars
        if all(_n(row.get(k)) is not None for k in ("open", "high", "low", "close"))
    ]

    fig = plt.figure(figsize=(14, 7.5), dpi=180, facecolor="#07100c")
    grid = fig.add_gridspec(1, 2, width_ratios=(4.8, 2.2), wspace=0.04)
    ax = fig.add_subplot(grid[0, 0])
    ladder = fig.add_subplot(grid[0, 1], sharey=ax)

    for axis in (ax, ladder):
        axis.set_facecolor("#0b1511")
        axis.tick_params(colors="#cbd5cf", labelsize=8)
        for spine in axis.spines.values():
            spine.set_color("#1d2a24")
        axis.grid(True, axis="y", alpha=0.18, color="#66736c")

    for i, row in enumerate(bars):
        op, hi, lo, cl = (_n(row[k]) for k in ("open", "high", "low", "close"))
        rising = cl >= op
        body_bottom = min(op, cl)
        body_height = max(abs(cl - op), 0.01)
        ax.vlines(i, lo, hi, color="#65e35c" if rising else "#ff5d5d", linewidth=1)
        ax.add_patch(
            Rectangle(
                (i - 0.32, body_bottom),
                0.64,
                body_height,
                facecolor="#65e35c" if rising else "#ff5d5d",
                edgecolor="none",
                alpha=0.9,
            )
        )

    gamma = (raw.get("market_state") or {}).get("gamma") or {}
    for key, label, color in (
        ("put_wall", "PUT WALL", "#4c9cff"),
        ("call_wall", "CALL WALL", "#ff5d5d"),
    ):
        level = _n(gamma.get(key))
        if level is not None:
            ax.axhline(level, color=color, linewidth=1.4, linestyle="--", alpha=0.85)
            ax.text(
                0.01,
                level,
                f" {label} {level:,.2f}",
                transform=ax.get_yaxis_transform(),
                color=color,
                fontsize=8,
                va="bottom",
            )

    origin = _n((journey.get("origin") or {}).get("price"))
    if origin is not None:
        ax.axhline(origin, color="#f4bd3b", linewidth=1.0, alpha=0.7)
        ax.text(
            0.01,
            origin,
            f" ORIGIN {origin:,.2f}",
            transform=ax.get_yaxis_transform(),
            color="#f4bd3b",
            fontsize=8,
            va="top",
        )

    changes = positioning.get("top_changes") or []
    levels = [x["strike"] for x in changes if _n(x.get("strike")) is not None]
    deltas = [x["oi_delta"] for x in changes if _n(x.get("strike")) is not None]
    labels = [f"{x.get('side','?')} ΔOI" for x in changes if _n(x.get("strike")) is not None]
    if levels:
        max_abs = max(abs(x) for x in deltas) or 1.0
        for y, delta, label in zip(levels, deltas, labels):
            width = delta / max_abs
            ladder.barh(
                y,
                width,
                height=max(0.8, abs(y) * 0.00018),
                color="#65e35c" if delta > 0 else "#ff5d5d",
                alpha=0.78,
            )
            ladder.text(
                width + (0.02 if width >= 0 else -0.02),
                y,
                f"{label} {delta:+,.0f}",
                color="#dfe7e2",
                fontsize=7,
                va="center",
                ha="left" if width >= 0 else "right",
            )

    current = _n(parsed.get("cfd_price") or parsed.get("future_price"))
    if current is not None:
        ax.axhline(current, color="#ffffff", linewidth=1.0, alpha=0.55)
        ladder.axhline(current, color="#ffffff", linewidth=1.0, alpha=0.55)
        ladder.text(
            0.02,
            current,
            f"SPOT {current:,.2f}",
            transform=ladder.get_yaxis_transform(),
            color="#ffffff",
            fontsize=8,
            va="bottom",
        )

    ax.set_xlim(-1, max(len(bars), 1))
    if bars:
        ax.set_xticks(range(0, len(bars), max(1, len(bars) // 8)))
        ax.set_xticklabels(
            [
                str(bars[i].get("datetime") or "")[11:16]
                for i in range(0, len(bars), max(1, len(bars) // 8))
            ],
            rotation=0,
        )

    ladder.set_xlim(-1.15, 1.15)
    ladder.set_xlabel("ΔOI magnitude (normalized)", color="#9aa79f", fontsize=8)
    ladder.tick_params(axis="y", labelleft=False)
    ax.set_ylabel("CFD price", color="#9aa79f", fontsize=9)

    squeeze = (psych.get("squeeze") or {}).get("label") or journey.get("squeeze_state") or "UNKNOWN"
    direction = journey.get("direction") or "UNKNOWN"
    actor = (psych.get("actor_map") or {}).get("player_hypothesis") or "NEUTRAL"
    regime = (psych.get("reaction_matrix") or {}).get("regime") or "UNKNOWN"
    fig.suptitle(
        "GOLD MARKET PSYCHOLOGY — PRICE JOURNEY × POSITIONING",
        color="#f1f5f2",
        fontsize=14,
        fontweight="bold",
        x=0.05,
        ha="left",
    )
    fig.text(
        0.05,
        0.935,
        f"{timeframe.upper()} path {direction} | origin {origin if origin is not None else '—'} | "
        f"pressure {squeeze} | efficiency {journey.get('efficiency') if journey.get('efficiency') is not None else '—'} | regime {regime}",
        color="#9aa79f",
        fontsize=9,
        ha="left",
    )
    fig.text(
        0.705,
        0.915,
        f"ACTOR MAP: {actor}",
        color="#f1f5f2",
        fontsize=9,
        fontweight="bold",
        ha="center",
    )
    fig.text(
        0.05,
        0.025,
        "OI change is positioning context — not proof of buyer/seller identity. "
        "Dealer behavior is a model hypothesis, not observed inventory.",
        color="#9aa79f",
        fontsize=7.5,
    )

    buf = BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


__all__ = ["render_market_psychology_chart"]
