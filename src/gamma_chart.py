"""Render compact and full multi-expiration GEX tables."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Any


BANGKOK_TZ = timezone(timedelta(hours=7))
COMPACT_ROW_COUNT = 30


def _observed_columns(gamma_matrix: dict[str, Any]) -> list[dict[str, Any]]:
    columns = [
        c for c in (gamma_matrix.get("columns") or [])
        if c.get("status") == "OBSERVED"
    ]
    return columns or list(gamma_matrix.get("columns") or [])


def _compact_rows(
    gamma_matrix: dict[str, Any],
    *,
    row_count: int = COMPACT_ROW_COUNT,
) -> list[dict[str, Any]]:
    """Select up to 30 real source strikes around current Futures price."""
    rows = [
        row for row in (gamma_matrix.get("matrix") or [])
        if isinstance(row, dict) and isinstance(row.get("strike"), (int, float))
    ]
    current_price = gamma_matrix.get("current_price")
    if isinstance(current_price, (int, float)) and len(rows) > row_count:
        rows = sorted(
            rows,
            key=lambda row: abs(float(row["strike"]) - float(current_price)),
        )[:row_count]
    return sorted(rows, key=lambda row: float(row["strike"]), reverse=True)


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _format_time(value: Any) -> str:
    if value is None or value == "":
        return "UNKNOWN"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return str(value)
    if dt.tzinfo is None:
        return str(value)
    return dt.astimezone(BANGKOK_TZ).strftime("%d %b %Y %H:%M ICT")


def _display_strike(strike_futures: Any, context: dict[str, Any]) -> float | None:
    strike = _num(strike_futures)
    future = _num(context.get("future_price"))
    cfd = _num(context.get("cfd_price"))
    if strike is None:
        return None
    if future is None or cfd is None:
        return strike
    return round(strike - future + cfd, 5)

def _row_total_gex(row: dict[str, Any], columns: list[dict[str, Any]]) -> float:
    return sum(
        float(row.get(col.get("code")) or 0.0)
        for col in columns
        if isinstance(row.get(col.get("code")), (int, float))
    )


def _trim_full_rows(
    rows: list[dict[str, Any]],
    columns: list[dict[str, Any]],
    context: dict[str, Any],
) -> list[dict[str, Any]]:
    """Keep the local gamma map readable while preserving the strongest distant GEX."""
    current = _num(context.get("cfd_price"))
    if current is None:
        return rows
    local: list[dict[str, Any]] = []
    distant: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        displayed = _display_strike(row.get("strike"), context)
        if displayed is None:
            continue
        distance = abs(displayed - current)
        total_gex = _row_total_gex(row, columns)
        if distance <= 125.0:
            local.append(row)
        elif abs(total_gex) >= 1_000_000.0:
            distant.append((abs(total_gex), row))
    # A long tail of 1M+ rows can still make mobile FULL DATA unreadable.
    # Preserve the strongest distant concentrations while keeping the local map intact.
    distant.sort(key=lambda pair: pair[0], reverse=True)
    retained = local + [row for _, row in distant[:24]]
    # FULL DATA keeps the strongest distant GEX rows, but the final rendered
    # table must always remain a true descending price ladder.
    return sorted(
        retained,
        key=lambda row: (
            _display_strike(row.get("strike"), context)
            if _display_strike(row.get("strike"), context) is not None
            else float("-inf")
        ),
        reverse=True,
    )


def _draw_current_price_marker(
    ax: Any,
    table: Any,
    rows: list[dict[str, Any]],
    context: dict[str, Any],
) -> float | None:
    """Highlight the strike row nearest current CFD without covering its text."""
    current = _num(context.get("cfd_price"))
    if current is None or not rows:
        return None

    displayed = [_display_strike(row.get("strike"), context) for row in rows]
    candidates = [
        (idx, value) for idx, value in enumerate(displayed) if value is not None
    ]
    if not candidates:
        return None

    nearest_idx, _ = min(candidates, key=lambda item: abs(item[1] - current))
    table_row = nearest_idx + 1  # +1 for header row

    # Highlight the entire active-strike row in gold. The strike/value text
    # remains untouched, so the PRICE (CFD) number can never be overwritten.
    for col_index in range(len(table.get_celld()) and max(k[1] for k in table.get_celld().keys()) + 1):
        cell = table.get_celld().get((table_row, col_index))
        if cell is None:
            continue
        cell.set_edgecolor("#facc15")
        cell.set_linewidth(1.6)

    cell = table.get_celld().get((table_row, 0))
    if cell is not None:
        y = cell.get_y()
        h = cell.get_height()
        ax.plot(
            [0.01, 0.99],
            [y, y],
            transform=ax.transAxes,
            color="#facc15",
            linewidth=1.2,
            solid_capstyle="butt",
            zorder=50,
        )
        ax.plot(
            [0.01, 0.99],
            [y + h, y + h],
            transform=ax.transAxes,
            color="#facc15",
            linewidth=1.2,
            solid_capstyle="butt",
            zorder=50,
        )
    return current


def _render(gamma_matrix: dict[str, Any], *, full: bool) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    all_columns = _observed_columns(gamma_matrix)
    display_columns = gamma_matrix.get("display_columns") or all_columns[:7]
    columns = all_columns if full else list(display_columns)
    all_rows = list(gamma_matrix.get("matrix") or [])
    if not columns or not all_rows:
        raise ValueError("GAMMA_MATRIX_EMPTY")

    context = gamma_matrix.get("display_context") or {}
    rows = all_rows if full else _compact_rows(gamma_matrix)
    if full:
        rows = _trim_full_rows(rows, columns, context)
    if not rows:
        raise ValueError("GAMMA_MATRIX_EMPTY")

    display_in_cfd = (
        _num(context.get("future_price")) is not None
        and _num(context.get("cfd_price")) is not None
    )

    ncols = len(columns)
    fig_width = max(12.5, 2.0 + 1.65 * ncols)
    row_count = len(rows) + 1
    fig_height = max(
        7.0 if not full else 8.0,
        1.7 + (0.28 if not full else 0.19) * min(row_count, 145),
    )

    fig, ax = plt.subplots(
        figsize=(fig_width, fig_height),
        dpi=260 if full else 240,
        facecolor="white",
    )
    ax.axis("off")

    headers = [
        "PRICE (CFD)" if display_in_cfd else "PRICE (FUTURES)"
    ] + [
        (
            f"{col.get('code', 'UNKNOWN')}\n"
            f"DTE {float(col['dte']):.2f}"
            if isinstance(col.get("dte"), (int, float))
            else f"{col.get('code', 'UNKNOWN')}\nDTE —"
        )
        for col in columns
    ]

    cell_text: list[list[str]] = []
    cell_colors: list[list[str]] = []

    for row in rows:
        displayed_strike = _display_strike(row.get("strike"), context)
        values = [
            f"{displayed_strike:,.2f}" if displayed_strike is not None else "UNKNOWN"
        ]
        colors = ["#eeeeee"]
        for col in columns:
            value = row.get(col["code"])
            values.append(
                "" if value is None else f"{float(value) / 1_000_000:+.2f}"
            )
            if value is None:
                colors.append("#ffffff")
            elif value > 0:
                colors.append("#b7e1cd")
            elif value < 0:
                colors.append("#f4b6b6")
            else:
                colors.append("#d9dee7")
        cell_text.append(values)
        cell_colors.append(colors)

    totals_map = gamma_matrix.get("totals") or {}
    total_values = ["TOTAL"]
    total_colors = ["#d0d7de"]

    for col in columns:
        value = totals_map.get(col["code"])
        total_values.append(
            "" if value is None else f"{float(value) / 1_000_000:+.2f}"
        )
        total_colors.append(
            "#b7e1cd"
            if isinstance(value, (int, float)) and value > 0
            else "#f4b6b6"
            if isinstance(value, (int, float)) and value < 0
            else "#d9dee7"
        )

    cell_text.append(total_values)
    cell_colors.append(total_colors)

    table = ax.table(
        cellText=cell_text,
        colLabels=headers,
        cellColours=cell_colors,
        cellLoc="center",
        bbox=[0.01, 0.035 if not full else 0.025, 0.98, 0.90 if not full else 0.94],
        colWidths=[0.12] + [0.88 / ncols] * ncols,
    )
    table.auto_set_font_size(False)
    table.set_fontsize(8.5 if full else 9.5)
    table.scale(1, 1.10 if full else 1.12)

    total_row_index = len(rows) + 1
    for col_index in range(ncols + 1):
        total_cell = table.get_celld().get((total_row_index, col_index))
        if total_cell is not None:
            total_cell.set_height(0.062 if full else 0.082)
            total_cell.get_text().set_fontsize(8.7 if full else 10.0)
            total_cell.get_text().set_weight("bold")
            total_cell.set_facecolor("#f4f7f6")
            total_cell.set_edgecolor("#1f2937")

    for (row_index, _col_index), cell in table.get_celld().items():
        cell.set_edgecolor("#333333")
        if row_index == 0:
            cell.set_height(0.145 if full else 0.225)
            cell.get_text().set_weight("bold")
            cell.get_text().set_color("white")
            cell.get_text().set_fontsize(10.5 if full else 15)
            cell.set_facecolor("#263238")

    # Force the table layout before reading cell geometry; without this draw
    # pass Matplotlib can expose stale y-coordinates and place CURRENT on TOTAL.
    fig.canvas.draw()
    live_current = _draw_current_price_marker(ax, table, rows, context)

    title = (
        "GOLD GAMMA TABLE — FULL DATA"
        if full
        else "GOLD GAMMA TABLE — Multi-Expiration"
    )
    if not full:
        source_strikes = [
            _num(row.get("strike"))
            for row in rows
            if _num(row.get("strike")) is not None
        ]
        source_span = (
            max(source_strikes) - min(source_strikes)
            if len(source_strikes) >= 2
            else None
        )
        subtitle = (
            f"{len(rows)} source strikes around current Futures"
            + (f" • ~{source_span:.0f} source span" if source_span is not None else "")
            + " • PRICE converted to CFD • DTE in header • USD M per 1% move"
            + (f" • ◀ LIVE {live_current:,.2f}" if live_current is not None else "")
        )
    else:
        subtitle = (
            f"All available observed strikes and series ({len(all_columns)}) "
            "• USD M per 1% move • blank = no source observation"
            + (f" • ◀ LIVE {live_current:,.2f}" if live_current is not None else "")
        )

    fig.suptitle(
        title,
        fontsize=17 if not full else 15,
        weight="bold",
        y=0.985,
    )

    meta_parts = [
        f"TIME {_format_time(context.get('observed_at'))}",
        f"CFD {_num(context.get('cfd_price')):,.2f}" if _num(context.get("cfd_price")) is not None else "CFD UNKNOWN",
        f"FUTURES {_num(context.get('future_price')):,.2f}" if _num(context.get("future_price")) is not None else "FUTURES UNKNOWN",
        f"BASIS {_num(context.get('basis_diff')):,.2f}" if _num(context.get("basis_diff")) is not None else "BASIS UNKNOWN",
        f"IV {_num(context.get('iv')):.2f}%" if _num(context.get("iv")) is not None else "IV UNKNOWN",
        (
            f"GEX CHANGE (1H) {_num(context.get('gex_change_1h')) / 1_000_000:+.2f}M"
            if _num(context.get("gex_change_1h")) is not None
            else "GEX CHANGE (1H) UNKNOWN"
        ),
    ]
    fig.text(
        0.5,
        0.945 if not full else 0.96,
        " | ".join(meta_parts),
        ha="center",
        fontsize=9.5 if not full else 9,
        weight="bold",
    )
    fig.text(0.5, 0.008, subtitle, ha="center", fontsize=8)

    fig.tight_layout(
        rect=(0.015, 0.025, 0.985, 0.955 if full else 0.96)
    )

    out = BytesIO()
    fig.savefig(
        out,
        format="png",
        bbox_inches="tight",
        facecolor="white",
        pil_kwargs={"compress_level": 9},
    )
    plt.close(fig)
    return out.getvalue()


def render_gamma_table(
    gamma_matrix: dict[str, Any],
    title: str = "Gold Gamma Table",
    context: dict[str, Any] | None = None,
) -> bytes:
    """Compact table for the primary user-facing Gamma image."""
    if context:
        gamma_matrix = dict(gamma_matrix, display_context=dict(context))
    return _render(gamma_matrix, full=False)


def render_gamma_table_full(
    gamma_matrix: dict[str, Any],
    context: dict[str, Any] | None = None,
) -> bytes:
    """Full available observed matrix, every stored strike."""
    if context:
        gamma_matrix = dict(gamma_matrix, display_context=dict(context))
    return _render(gamma_matrix, full=True)
