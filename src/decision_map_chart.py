"""Vertical level map: where price sits against the levels that change the view."""
from __future__ import annotations

import io
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from src.brief_card import brief_facts, gamma_label

BG, TEXT, GOLD = "#0a0907", "#e8e2d0", "#e6bd4f"
LEVELS = (  # key, label, colour, width
    ("max_pain", "MAX PAIN (reference)", "#8a8577", 1.0),
    ("call_wall", "CALL WALL", "#4c8dff", 2.0),
    ("high", "CONTROL HIGH", "#3ecf8e", 3.0),
    ("cfd", "CURRENT CFD", GOLD, 4.0),
    ("low", "CONTROL LOW", "#ff6b6b", 3.0),
    ("put_wall", "PUT WALL", "#ffb454", 2.0),
)


def map_rows(facts: dict[str, Any]) -> list[tuple[float, str, str, float]]:
    """Highest first; levels at the same price share one row."""
    rows: list[tuple[float, str, str, float]] = []
    for key, label, colour, width in sorted(
        (x for x in LEVELS if facts.get(x[0]) is not None), key=lambda x: -facts[x[0]]
    ):
        price = facts[key]
        if rows and abs(rows[-1][0] - price) < 0.05:
            old = rows[-1]
            rows[-1] = (old[0], f"{old[1]} + {label}", colour if width > old[3] else old[2], max(width, old[3]))
        else:
            rows.append((price, label, colour, width))
    return rows


def render_decision_map(decision: Any) -> bytes | None:
    facts = brief_facts(decision)
    if decision.data_truth != "FRESH" or facts["cfd"] is None:
        return None
    rows = map_rows(facts)
    fig, ax = plt.subplots(figsize=(6, 8), dpi=160)
    try:
        fig.patch.set_facecolor(BG)
        ax.set_facecolor(BG)
        ax.axis("off")
        ax.set_xlim(0, 1)
        ax.set_ylim(-1.2, len(rows))
        for i, (price, label, colour, width) in enumerate(rows):
            y = len(rows) - 1 - i  # evenly spaced, so labels never collide
            ax.hlines(y, 0.02, 0.98, colors=colour, linewidth=width)
            ax.text(0.02, y + 0.12, f"{price:,.2f}", color=TEXT, fontsize=15, fontweight="bold")
            ax.text(0.98, y + 0.12, label, color=colour, fontsize=9, ha="right")
        arrows = {"bullish": "UP", "bearish": "DOWN"}
        footer = "  ".join(f"{tf.upper()} {arrows.get(v, '-')}" for tf, v in facts["trends"].items() if v)
        extra = f"NET GEX {gamma_label(facts['net_gex'])}"
        if facts["iv"] is not None:
            extra += f"  |  IV {facts['iv']:.1f}%"
        ax.text(0.5, -0.8, f"{footer}\n{extra}", color=TEXT, fontsize=10, ha="center")
        ax.set_title(f"XAUUSD DECISION MAP  {decision.as_of_ict}", color=GOLD, fontsize=13)
        out = io.BytesIO()
        fig.savefig(out, format="png", facecolor=BG, bbox_inches="tight")
        return out.getvalue()
    finally:
        plt.close(fig)
