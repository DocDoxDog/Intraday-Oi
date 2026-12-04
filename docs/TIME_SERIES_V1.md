# GOLD OI BOT — Time Series V1

## Purpose

Time Series V1 makes the market state point-in-time. Every feature has an
observation timestamp and is evaluated only against observations at or before
the runtime as_of clock.

## Layers

1. Raw price bars
   - Twelve Data OHLCV at M1, M5, M15, M30, H1, H4, D1.
   - Each bar carries event_time, is_final, source and validation status.
   - In-progress bars remain visible but are not used as final evidence.

2. Option snapshot series
   - QuikStrike/OI snapshots remain a separate time series.
   - OI is treated as a snapshot/context dimension, not an assumed tick-level
     directional flow.
   - Latest-to-previous deltas and per-hour velocity are descriptive only.

3. Derived time-series features
   - 5m / 15m / 1h / 4h / 1d returns.
   - Rolling return volatility and return z-score.
   - Rolling mean/std and 3-sigma price bands.
   - Session high/low/range/location.
   - Gap/staleness coverage diagnostics.

4. Cross-timeframe alignment
   - Summarizes whether short-term price direction is aligned or mixed across
     available timeframes.
   - Missing data remains UNKNOWN/missing; it is never coerced to neutral.

5. News event windows
   - For scheduled news, align M5 bars to event time.
   - Preserve pre-event, release, post-T+5 and post-T+30 returns only when the
     corresponding future window has actually elapsed.
   - This prevents post-event data from leaking into pre-event analysis.

## Clock rules

- event_time: market/source observation time.
- detected_at: when the bot observed the source.
- as_of: the decision clock for the analysis run.
- All timestamps are normalized to UTC internally.
- Customer-facing event clock is rendered in Asia/Bangkok.

## Backtest rule

A feature at time t may use:

observation_time <= t

It may not use:
- a later bar,
- a later news update,
- a later OI snapshot,
- a later Actual/Forecast value,
- or a future outcome label.

Outcome tables are separate from feature tables so research can evaluate MFE,
MAE, forward return and node hits without contaminating the feature snapshot.

## Research windows

Recommended canonical windows:

- Micro: M1 / M5
- Intraday: M15 / M30 / H1
- Structure: H4 / D1
- Session: Bangkok day + market-session boundaries
- Event: T-90 / T-15 / LOCK / Release / T+5 / T+30
- Historical comparison: H-1, H-2, session open, previous session, then D-1 /
  W-1 / M-1 where coverage exists.

The runtime should choose the best available comparison based on timestamp
distance and coverage instead of assuming a fixed previous snapshot.
