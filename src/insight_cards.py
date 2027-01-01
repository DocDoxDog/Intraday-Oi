"""Extra customer cards: macro/calendar, quant statistics and option volatility.

Every number comes from data the bot already holds. A card whose data is missing
is skipped rather than filled with placeholders, and none of them creates an
order, entry, stop or target. Image text is English because CI runners do not
ship a Thai font; the Telegram captions are Thai.
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import os
import statistics
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Iterable

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from src.analyst_read import _trading_day
from src.market_calendar import is_bar_open, parse_market_timestamp
from src.tv_chart import BG, CALL, DOWN, GOLD, GRID, MUTED, OUTPUT_DPI, PUT, TEXT, UP

ICT = timezone(timedelta(hours=7))
ROOT = Path(__file__).resolve().parents[1]
H1_PER_YEAR = 23 * 252  # gold trades about 23 hours a day
MIN_H1_BARS = 120
ADF_CRITICAL_5PCT = -2.86
PANEL = "#171d28"


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _png(fig: Any) -> bytes:
    buffer = BytesIO()
    try:
        fig.savefig(buffer, format="png", dpi=OUTPUT_DPI, facecolor=BG,
                    pil_kwargs={"compress_level": 6})
    finally:
        plt.close(fig)
    return buffer.getvalue()


def _panel(ax: Any, title: str) -> None:
    ax.set_facecolor(PANEL)
    ax.set_title(title, color=GOLD, fontsize=13, loc="left", pad=8, fontweight="bold")
    ax.tick_params(colors=MUTED, labelsize=9)
    for spine in ax.spines.values():
        spine.set_color(GRID)


def _table(ax: Any, title: str, header: list[str], rows: list[list[str]],
           widths: list[float], colours: list[list[str]] | None = None) -> None:
    _panel(ax, title)
    ax.set_xticks([])
    ax.set_yticks([])
    step = 1.0 / (max(len(rows), 7) + 1)
    lefts = [sum(widths[:i]) + 0.012 for i in range(len(widths))]
    for x, name in zip(lefts, header):
        ax.text(x, 1 - step * 0.5, name, color=MUTED, fontsize=9.5, va="center",
                transform=ax.transAxes, fontweight="bold")
    for r, row in enumerate(rows):
        y = 1 - step * (r + 1.5)
        ax.axhline(y + step * 0.5, color=GRID, lw=0.7)
        for c, (x, cell) in enumerate(zip(lefts, row)):
            ax.text(x, y, cell, color=colours[r][c] if colours else TEXT, fontsize=10,
                    va="center", transform=ax.transAxes, clip_on=True)
    ax.set_ylim(0, 1)


# ---------------------------------------------------------------- calendar/macro

def load_calendar(
    now: datetime,
    live_items: Iterable[dict[str, Any]] = (),
    *,
    archive: Path | None = None,
) -> list[dict[str, Any]]:
    """USD calendar rows from the news archive, overridden by this run's feed."""
    rows: list[dict[str, Any]] = []
    path = archive or ROOT / "data" / "news" / "news_history.jsonl"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if '"ff_calendar"' in line:
                rows.append(json.loads(line))
    except (OSError, ValueError):
        pass
    rows.extend(live_items)
    events: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("source") != "ff_calendar":
            continue
        when = parse_market_timestamp(row.get("scheduled_at_utc"))
        title = str(row.get("title") or "").removeprefix("USD — ").strip()
        if when is None or not title:
            continue
        previous = events.get((title, when.isoformat()), {})
        merged = {**previous, **{k: v for k, v in row.items() if v not in (None, "")}}
        events[(title, when.isoformat())] = {**merged, "title": title, "when": when}
    impact_rank = {"CRITICAL": 3, "HIGH": 3, "MEDIUM": 2}
    picked = [
        event for event in events.values()
        if now - timedelta(hours=24) <= event["when"] <= now + timedelta(days=7)
        and (impact_rank.get(str(event.get("impact")).upper(), 0) >= 2
             or "holiday" in event["title"].lower())
    ]
    picked.sort(key=lambda e: (e["when"], -impact_rank.get(str(e.get("impact")).upper(), 0), e["title"]))
    upcoming = [e for e in picked if e["when"] >= now]
    released = [e for e in picked if e["when"] < now]
    return (released[-3:] + upcoming)[:11]


def gold_playbook(title: str) -> str:
    """Typical first transmission of a surprise; not a forecast."""
    name = title.lower()
    if "holiday" in name:
        return "thin liquidity"
    if any(k in name for k in ("fomc", "fed chair", "powell", "federal funds")):
        return "hawkish: gold - / dovish: gold +"
    if any(k in name for k in ("unemployment claims", "unemployment rate")):
        return "above fcst: gold + (weaker jobs)"
    if any(k in name for k in ("cpi", "pce", "ppi", "non-farm", "hourly earnings", "adp",
                               "retail sales", "pmi", "gdp", "jolts", "consumer confidence",
                               "consumer sentiment", "durable goods")):
        return "above fcst: USD + / gold -"
    return "-"


# series id -> (label, sign of a rise for gold)
MACRO_SERIES = {
    "real_10y": ("US 10Y real yield", -1),
    "nominal_2y": ("US 2Y yield", -1),
    "nominal_10y": ("US 10Y yield", -1),
    "policy_rate": ("Fed funds rate", -1),
    "breakeven_10y": ("10Y breakeven inflation", 1),
    "broad_usd": ("Broad USD index", -1),
}


def render_macro_calendar(parsed: dict[str, Any], events: list[dict[str, Any]], now: datetime) -> bytes | None:
    series = (parsed.get("macro_state") or {}).get("series") or {}
    macro_rows, macro_colours = [], []
    for key, (label, sign) in MACRO_SERIES.items():
        item = series.get(key) or {}
        value = _num(item.get("value"))
        if value is None:
            continue
        unit = "%" if item.get("change_unit") == "percent" else "pp"
        changes = [_num(item.get("change_5obs")), _num(item.get("change_20obs"))]
        stale = item.get("freshness") != "FRESH"
        move = {"UP": 1, "DOWN": -1}.get(item.get("direction_5obs"), 0) * sign
        effect, colour = {1: ("tailwind", UP), -1: ("headwind", DOWN), 0: ("neutral", MUTED)}[move]
        if stale:
            effect, colour = "stale - ignore", MUTED
        macro_rows.append([
            label, f"{value:.2f}",
            *["-" if v is None else f"{v:+.2f} {unit}" for v in changes],
            str(item.get("as_of") or "-"), effect,
        ])
        macro_colours.append([TEXT, TEXT, TEXT, TEXT, MUTED, colour])
    if not events and not macro_rows:
        return None

    fig, (top, bottom) = plt.subplots(2, 1, figsize=(16, 10), facecolor=BG,
                                      gridspec_kw={"height_ratios": [1.45, 1]})
    fig.subplots_adjust(left=0.025, right=0.975, top=0.865, bottom=0.07, hspace=0.18)
    fig.text(0.025, 0.955, "XAUUSD  |  US CALENDAR & MACRO DRIVERS", color=TEXT, fontsize=20, fontweight="bold")
    fig.text(0.025, 0.922, f"As of {now.astimezone(ICT):%a %d %b %Y %H:%M} ICT", color=MUTED, fontsize=11)

    cal_rows, cal_colours = [], []
    for event in events:
        released = event["when"] < now
        minutes = (event["when"] - now).total_seconds() / 60
        countdown = "released" if released else (
            f"in {minutes / 60:.0f} h" if minutes >= 90 else f"in {minutes:.0f} min")
        impact = str(event.get("impact") or "-").upper()
        base = MUTED if released else TEXT
        cal_rows.append([
            f"{event['when'].astimezone(ICT):%a %d %H:%M}", countdown, impact, event["title"][:42],
            str(event.get("forecast") or "-"), str(event.get("previous") or "-"),
            str(event.get("actual") or "-"), gold_playbook(event["title"]),
        ])
        impact_colour = DOWN if impact in ("HIGH", "CRITICAL") else PUT
        cal_colours.append([base, base, impact_colour, base, base, base, base, base])
    if not cal_rows:
        cal_rows, cal_colours = [["-", "", "", "No USD medium/high events on file for the next 7 days",
                                  "", "", "", ""]], [[MUTED] * 8]
    _table(top, "ECONOMIC CALENDAR (ICT)",
           ["Time", "Status", "Impact", "Event", "Forecast", "Previous", "Actual", "Typical reaction"],
           cal_rows, [0.09, 0.07, 0.065, 0.27, 0.065, 0.065, 0.06, 0.28], cal_colours)
    if macro_rows:
        _table(bottom, "SLOW DRIVERS (FRED, daily)",
               ["Series", "Level", "5 obs", "20 obs", "As of", "For gold (5 obs)"],
               macro_rows, [0.27, 0.11, 0.14, 0.14, 0.14, 0.18], macro_colours)
    else:
        bottom.axis("off")
    fig.text(0.025, 0.025, "Calendar: Forex Factory (actual shows only when the feed publishes it). "
             "Reactions and tailwind/headwind are usual relationships, not forecasts.",
             color=MUTED, fontsize=10)
    return _png(fig)


# ---------------------------------------------------------------------- quant

def load_h1(parsed: dict[str, Any], now: datetime, *, root: Path | None = None) -> list[tuple]:
    """Completed H1 bars: repository warehouse plus the current provider payload."""
    rows: list[dict[str, Any]] = []
    for path in sorted((root or ROOT / "data" / "ohlcv").glob("XAUUSD_H1_*.csv.gz"))[-4:]:
        try:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                rows.extend(csv.DictReader(handle))
        except (OSError, EOFError, csv.Error):
            continue
    rows.extend(((parsed.get("technical_context") or {}).get("ohlcv") or {}).get("h1") or [])
    bars: dict[datetime, tuple] = {}
    for row in rows:
        try:
            start = parse_market_timestamp(row.get("ts_utc") or row.get("datetime") or row.get("time"))
            o, h, l, c = (float(row[k]) for k in ("open", "high", "low", "close"))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if start is None or start + timedelta(hours=1) > now or not is_bar_open(start, "h1") or c <= 0:
            continue
        bars[start] = (start, o, h, l, c)
    return [bars[key] for key in sorted(bars)]


def mean_reversion(closes: list[float]) -> dict[str, float | None]:
    """Dickey-Fuller regression dp = a + b*p(-1) on log prices."""
    p = [math.log(c) for c in closes]
    x, y = p[:-1], [b - a for a, b in zip(p, p[1:])]
    mean_x, mean_y = statistics.fmean(x), statistics.fmean(y)
    sxx = sum((v - mean_x) ** 2 for v in x)
    if len(x) < 30 or sxx <= 0:
        return {"b": None, "t": None, "half_life": None}
    b = sum((u - mean_x) * (v - mean_y) for u, v in zip(x, y)) / sxx
    a = mean_y - b * mean_x
    sse = sum((v - a - b * u) ** 2 for u, v in zip(x, y))
    error = math.sqrt(sse / (len(x) - 2) / sxx)
    half_life = -math.log(2) / math.log1p(b) if -1 < b < 0 else None
    return {"b": b, "t": b / error if error else None, "half_life": half_life}


def variance_ratio(returns: list[float], q: int = 8) -> tuple[float | None, float | None]:
    """Lo-MacKinlay VR(q) with the heteroskedasticity-robust z statistic."""
    n = len(returns)
    if n < q * 10:
        return None, None
    mu = statistics.fmean(returns)
    dev = [r - mu for r in returns]
    total = sum(d * d for d in dev)
    if total <= 0:
        return None, None
    vr, theta = 1.0, 0.0
    for k in range(1, q):
        weight = 2 * (1 - k / q)
        vr += weight * sum(dev[i] * dev[i - k] for i in range(k, n)) / total
        delta = sum(dev[i] ** 2 * dev[i - k] ** 2 for i in range(k, n)) / total ** 2
        theta += weight ** 2 * delta
    return vr, (vr - 1) / math.sqrt(theta) if theta > 0 else None


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    p = successes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


STATES = ("UP", "FLAT", "DOWN")


def markov(bars: list[tuple]) -> dict[str, Any] | None:
    """Three-state transition counts between consecutive H1 returns."""
    moves = [(b[0], math.log(b[4] / a[4]), b[0] - a[0] == timedelta(hours=1))
             for a, b in zip(bars, bars[1:])]
    usable = [r for _, r, adjacent in moves if adjacent]
    if len(usable) < 60:
        return None
    threshold = 0.25 * statistics.pstdev(usable)
    state = lambda r: 0 if r > threshold else 2 if r < -threshold else 1
    counts = [[0] * 3 for _ in range(3)]
    for (_, r0, ok0), (_, r1, ok1) in zip(moves, moves[1:]):
        if ok0 and ok1:
            counts[state(r0)][state(r1)] += 1
    total = sum(map(sum, counts))
    if not total:
        return None
    base = [sum(row[j] for row in counts) / total for j in range(3)]
    current = state(moves[-1][1])
    n = sum(counts[current])
    # An edge exists only when the interval for up or down excludes the base rate.
    edges = []
    for j in (0, 2):
        low, high = wilson(counts[current][j], n)
        if n and (low > base[j] or high < base[j]):
            edges.append((STATES[j], counts[current][j] / n, base[j]))
    return {"counts": counts, "base": base, "current": current, "n": n, "total": total, "edges": edges}


def quant_stats(bars: list[tuple]) -> dict[str, Any] | None:
    if len(bars) < MIN_H1_BARS:
        return None
    closes = [b[4] for b in bars]
    returns = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    window = 48
    z_series = []
    for i in range(max(window, len(closes) - 120), len(closes) + 1):
        sample = closes[i - window:i]
        sd = statistics.pstdev(sample)
        z_series.append((closes[i - 1] - statistics.fmean(sample)) / sd if sd else 0.0)
    annualise = math.sqrt(H1_PER_YEAR) * 100
    rolling = [statistics.pstdev(returns[i - 24:i]) * annualise for i in range(24, len(returns) + 1)]
    days: dict[Any, list[tuple]] = {}
    for bar in bars:
        days.setdefault(_trading_day(bar[0]), []).append(bar)
    keys = sorted(days)
    span = lambda group: max(b[2] for b in group) - min(b[3] for b in group)
    previous = [span(days[k]) for k in keys[:-1] if len(days[k]) >= 12][-14:]
    adr = statistics.fmean(previous) if len(previous) >= 5 else None
    hours: dict[int, list[float]] = {}
    for start, _, high, low, _ in bars:
        hours.setdefault(start.astimezone(ICT).hour, []).append(high - low)
    vr, vr_z = variance_ratio(returns[-480:])
    return {
        "bars": len(bars), "last": bars[-1][0], "z": z_series,
        "reversion": mean_reversion(closes[-240:]), "vr": vr, "vr_z": vr_z,
        "rv": rolling[-1], "rv_percentile": 100 * sum(v <= rolling[-1] for v in rolling) / len(rolling),
        "adr": adr, "day_range": span(days[keys[-1]]),
        "hours": {h: statistics.fmean(v) for h, v in sorted(hours.items()) if len(v) >= 5},
        "markov": markov(bars),
    }


def _quant_rows(stats: dict[str, Any]) -> tuple[list[list[str]], list[list[str]], str]:
    z = stats["z"][-1]
    reversion, vr, vr_z = stats["reversion"], stats["vr"], stats["vr_z"]
    significant = reversion["t"] is not None and reversion["t"] < ADF_CRITICAL_5PCT
    stretch = "stretched high" if z >= 2 else "stretched low" if z <= -2 else "inside +/-2"
    if vr_z is None or abs(vr_z) < 1.96:
        vr_read = "random walk not rejected"
    else:
        vr_read = "trending" if vr > 1 else "mean reverting"
    rows = [
        ["Z-score (48h)", f"{z:+.2f}", stretch],
        ["Dickey-Fuller t", "-" if reversion["t"] is None else f"{reversion['t']:.2f}",
         "reversion supported (5%)" if significant else "not significant"],
        ["Half-life", f"{reversion['half_life']:.0f} h" if significant and reversion["half_life"] else "-",
         "only shown when significant"],
        ["Variance ratio (8h)", "-" if vr is None else f"{vr:.2f}",
         vr_read + ("" if vr_z is None else f" (z {vr_z:+.1f})")],
        ["Realised vol (24h)", f"{stats['rv']:.1f}%", f"percentile {stats['rv_percentile']:.0f} of sample"],
    ]
    if stats["adr"]:
        rows.append(["Day range / ADR14", f"{stats['day_range'] / stats['adr'] * 100:.0f}%",
                     f"{stats['day_range']:.1f} of {stats['adr']:.1f} USD"])
    colours = [[TEXT, GOLD, MUTED] for _ in rows]
    chain = stats["markov"]
    if significant and abs(z) >= 2:
        verdict = "Stretched and reversion is statistically supported: watch for a fade, wait for price to confirm."
    elif vr_z is not None and abs(vr_z) >= 1.96 and vr > 1:
        verdict = "Trending behaviour in this sample: fading moves has had poor support."
    else:
        verdict = "No statistically reliable reversion or trend signal right now."
    if chain and not chain["edges"]:
        verdict += " Markov: no measurable next-hour edge."
    elif chain:
        name, p, base = chain["edges"][0]
        verdict += f" Markov: next hour {name} {p:.0%} vs {base:.0%} normally (in-sample only)."
    return rows, colours, verdict


def render_quant(stats: dict[str, Any] | None) -> bytes | None:
    if not stats:
        return None
    fig, axes = plt.subplots(2, 2, figsize=(16, 10), facecolor=BG,
                             gridspec_kw={"height_ratios": [1, 1], "width_ratios": [1.15, 1]})
    fig.subplots_adjust(left=0.05, right=0.975, top=0.87, bottom=0.115, hspace=0.3, wspace=0.16)
    fig.text(0.025, 0.955, "XAUUSD  |  QUANT STATE (H1)", color=TEXT, fontsize=20, fontweight="bold")
    fig.text(0.025, 0.922, f"{stats['bars']} completed bars, last {stats['last'].astimezone(ICT):%d %b %H:%M} ICT",
             color=MUTED, fontsize=11)

    ax = axes[0][0]
    _panel(ax, "DISTANCE FROM 48h MEAN (z-score, last 120 bars)")
    z = stats["z"]
    ax.plot(z, color=CALL, lw=1.6)
    for level, colour in ((2, DOWN), (0, MUTED), (-2, UP)):
        ax.axhline(level, color=colour, lw=0.9, ls="--")
    ax.scatter([len(z) - 1], [z[-1]], color=GOLD, s=45, zorder=3)
    ax.set_xticks([])

    rows, colours, verdict = _quant_rows(stats)
    _table(axes[0][1], "MEAN REVERSION / VOLATILITY", ["Measure", "Value", "Read"],
           rows, [0.34, 0.17, 0.49], colours)

    ax = axes[1][0]
    chain = stats["markov"]
    _panel(ax, "MARKOV: NEXT H1 MOVE GIVEN THE LAST ONE")
    if chain:
        shares = [[c / max(sum(row), 1) for c in row] for row in chain["counts"]]
        ax.imshow(shares, cmap="cividis", vmin=0, vmax=0.7, aspect="auto")
        for i, row in enumerate(shares):
            for j, share in enumerate(row):
                low, high = wilson(chain["counts"][i][j], sum(chain["counts"][i]))
                ax.text(j, i, f"{share:.0%}\n95% CI {low:.0%}-{high:.0%}", ha="center", va="center",
                        color="black" if share > 0.45 else "white", fontsize=10.5)
        ax.set_xticks(range(3), [f"next {s}\n(base {b:.0%})" for s, b in zip(STATES, chain["base"])])
        ax.set_yticks(range(3), [f"{'> ' if i == chain['current'] else ''}after {s}\n(n={sum(chain['counts'][i])})"
                                 for i, s in enumerate(STATES)])
    else:
        ax.text(0.5, 0.5, "Not enough consecutive bars", color=MUTED, ha="center", transform=ax.transAxes)

    ax = axes[1][1]
    _panel(ax, "AVERAGE H1 RANGE BY ICT HOUR (USD)")
    hours = stats["hours"]
    current = stats["last"].astimezone(ICT).hour
    ax.bar(list(hours), list(hours.values()), color=[GOLD if h == current else CALL for h in hours])
    ax.set_xticks(range(0, 24, 2))
    ax.grid(axis="y", color=GRID, lw=0.6)
    ax.set_axisbelow(True)

    fig.text(0.025, 0.05, verdict, color=GOLD, fontsize=12.5, fontweight="bold")
    fig.text(0.025, 0.02, "Historical statistics of this sample, not a forecast or a trade signal.",
             color=MUTED, fontsize=10)
    return _png(fig)


# ----------------------------------------------------------------- volatility

def vol_curves(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """Settlement smile, ATM IV, 2% skew and fly for each scraped expiry."""
    out = []
    for item in parsed.get("expiration_snapshots") or [parsed]:
        raw = item.get("raw_series") or {}
        forward = _num(item.get("future_price") or parsed.get("future_price"))
        dte = _num(item.get("dte") if item.get("dte") is not None else raw.get("dte"))
        points = {}
        for row in raw.get("strike_rows") or item.get("strike_rows") or []:
            strike, vol = _num(row.get("strike")), _num(row.get("vol"))
            if strike and vol and vol > 0:
                points[strike] = vol * 100 if vol <= 2 else vol
        if not forward or not dte or dte <= 0:
            continue
        smile = sorted((k, v) for k, v in points.items() if 0.93 <= k / forward <= 1.07)
        if len(smile) < 5:
            continue

        def at(level: float) -> float | None:
            for (k0, v0), (k1, v1) in zip(smile, smile[1:]):
                if k0 <= level <= k1:
                    return v0 + (v1 - v0) * (level - k0) / (k1 - k0)
            return None

        atm = at(forward)
        if atm is None:
            continue
        put_wing, call_wing = at(forward * 0.98), at(forward * 1.02)
        wings = put_wing is not None and call_wing is not None
        out.append({
            "code": str(item.get("expiration_code") or "front"), "dte": dte, "forward": forward,
            "smile": smile, "atm": atm,
            "sigma_move": forward * atm / 100 * math.sqrt(max(dte, 2 / 24) / 365),
            "skew": put_wing - call_wing if wings else None,
            "fly": (put_wing + call_wing) / 2 - atm if wings else None,
        })
    return sorted(out, key=lambda c: c["dte"])[:6]


def render_volatility(curves: list[dict[str, Any]], realized: float | None = None) -> bytes | None:
    if not curves:
        return None
    fig = plt.figure(figsize=(16, 10), facecolor=BG)
    grid = fig.add_gridspec(2, 2, left=0.05, right=0.975, top=0.87, bottom=0.08, hspace=0.3, wspace=0.14)
    fig.text(0.025, 0.955, "GOLD OPTIONS  |  VOLATILITY SURFACE SUMMARY", color=TEXT, fontsize=20, fontweight="bold")
    fig.text(0.025, 0.922, "QuikStrike settlement vol by strike. Skew and fly use strikes 2% either side of the forward.",
             color=MUTED, fontsize=11)
    palette = (GOLD, CALL, UP, PUT, "#c4b5fd", "#f9a8d4")

    ax = fig.add_subplot(grid[0, :])
    _panel(ax, "SMILE BY EXPIRY (IV % vs strike as % of forward)")
    for colour, curve in zip(palette, curves):
        ax.plot([k / curve["forward"] * 100 for k, _ in curve["smile"]], [v for _, v in curve["smile"]],
                color=colour, lw=2, marker="o", ms=3, label=f"{curve['code']}  {curve['dte']:.1f} DTE")
    ax.axvline(100, color=MUTED, ls="--", lw=0.9)
    ax.grid(color=GRID, lw=0.6)
    ax.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TEXT, fontsize=9)

    ax = fig.add_subplot(grid[1, 0])
    _panel(ax, "ATM IV TERM STRUCTURE")
    ax.plot([c["dte"] for c in curves], [c["atm"] for c in curves], color=GOLD, lw=2, marker="o")
    if realized:
        ax.axhline(realized, color=CALL, ls="--", lw=1.2, label=f"realised 24h {realized:.1f}%")
        ax.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TEXT, fontsize=9)
    ax.set_xlabel("days to expiry", color=MUTED, fontsize=9)
    ax.grid(color=GRID, lw=0.6)

    signed = lambda v: "-" if v is None else f"{v:+.1f}"
    _table(fig.add_subplot(grid[1, 1]), "PER EXPIRY",
           ["Expiry", "DTE", "ATM IV", "1 SD move", "Skew P-C", "Fly"],
           [[c["code"], f"{c['dte']:.1f}", f"{c['atm']:.1f}%", f"+/-{c['sigma_move']:.1f}",
             signed(c["skew"]), signed(c["fly"])] for c in curves],
           [0.24, 0.11, 0.17, 0.2, 0.16, 0.12])
    fig.text(0.025, 0.022, "Positive skew means downside strikes are priced richer. "
             "1 SD move is what the options price, not a target.", color=MUTED, fontsize=10)
    return _png(fig)


# -------------------------------------------------------------------- bundle

def enabled_cards() -> set[str]:
    """``OI_EXTRA_CARDS``: comma list of macro, quant, vol; 0/off/none disables."""
    raw = os.environ.get("OI_EXTRA_CARDS", "").strip().lower()
    if not raw or raw in {"1", "all", "on"}:
        return {"macro", "quant", "vol"}
    return {part.strip() for part in raw.split(",")}


def build_extra_cards(
    parsed: dict[str, Any],
    *,
    live_news: Iterable[dict[str, Any]] = (),
    now: datetime | None = None,
) -> list[tuple[str, bytes, str]]:
    """Return ``(filename, png, Thai caption)`` for every card that has data."""
    wanted = enabled_cards()
    now = now or datetime.now(timezone.utc)
    cards: list[tuple[str, bytes, str]] = []
    stats: dict[str, Any] | None = None

    def add(key: str, name: str, caption: str, render: Any) -> None:
        if key not in wanted:
            return
        try:
            png = render()
        except Exception as exc:  # noqa: BLE001 - an optional card must not block delivery.
            print(f"🟠 {name} card unavailable: {type(exc).__name__}: {exc}", flush=True)
            return
        if png:
            cards.append((name, png, caption))

    if wanted & {"quant", "vol"}:
        try:
            stats = quant_stats(load_h1(parsed, now))
        except Exception as exc:  # noqa: BLE001
            print(f"🟠 quant statistics unavailable: {type(exc).__name__}: {exc}", flush=True)
    # Text facts shared with the optional AI commentary.
    insights: list[str] = []
    if stats:
        insights.append("สถิติ H1: " + _quant_rows(stats)[2])
    events = load_calendar(now, live_news) if "macro" in wanted else []
    insights.extend(
        f"ข่าวสหรัฐที่รอ: {e['title']} {e['when'].astimezone(ICT):%d/%m %H:%M} น."
        for e in events if e["when"] >= now
    )
    parsed["_insights"] = insights[:5]
    add("macro", "07_calendar_macro.png", "ตารางข่าวสหรัฐ และตัวขับเคลื่อนมหภาคของทอง",
        lambda: render_macro_calendar(parsed, events, now))
    add("quant", "08_quant_state.png", "สถิติ H1: การกลับสู่ค่าเฉลี่ย Markov และความผันผวน (ข้อมูลย้อนหลัง ไม่ใช่สัญญาณเข้าเทรด)",
        lambda: render_quant(stats))
    add("vol", "09_volatility.png", "ภาพความผันผวนจากออปชันทองคำ",
        lambda: render_volatility(vol_curves(parsed), stats["rv"] if stats else None))
    return cards
