# 03 — Analytics, Metrics and Research Design

**Status:** PROPOSED research contract. Metrics should be calculated only from persisted, timestamped evidence.

## 1. Purpose

The analytical data platform should answer whether a feature or decision adds measurable value, not merely whether a chart or narrative looks convincing.

Every research result must be reproducible from:
- A point-in-time decision record.
- Exact source observations available at that time.
- Versioned feature calculations.
- A defined outcome horizon.
- A stated evaluation cohort and benchmark.
- A record of excluded / ambiguous observations.

## 2. Canonical analytical unit

The recommended unit is one **Decision Snapshot**:

- Instrument and price basis.
- Decision as-of timestamp.
- Session and market regime.
- Exact OHLC windows and coverage.
- Options snapshot ID, expiry, source trade date and freshness.
- Call/Put OI, Greeks, IV, GEX and gamma regime where valid.
- News/macro/COT context.
- Source-health and missing-field flags.
- Feature schema and calculation version.
- Action: BUY / SELL / WAIT / NO TRADE.
- Probability/confidence semantics and calibration version.
- Primary thesis, counter-thesis and invalidation conditions.
- Trade-plan version if one was published.

Do not create a decision record without enough information to reproduce what the system knew at the time.

## 3. Price-path metrics

For each timeframe/window (1m, 5m, 15m, 1h, and longer context where useful), calculate:

| Metric | Definition / use |
|---|---|
| Start / end | First and last confirmed bar close in the window |
| Return | Percentage and absolute move from start to end |
| High / low | Window extremes and timestamps |
| Range | High minus low; optionally normalized by ATR |
| Directional efficiency | Absolute net move divided by sum of absolute bar-to-bar moves |
| Maximum adverse excursion | Largest move against the scenario |
| Maximum favorable excursion | Largest move in favor of the scenario |
| Volatility | Realized range / realized volatility with explicit estimator |
| Path completeness | Expected bars vs observed valid bars |
| Staleness | Age of latest source bar relative to as-of time |
| Level interaction | Touch, wick-through, close-through, rejection, acceptance |
| Basis quality | Whether the price series and wall/strike levels use the same basis |

The system should never label a window LIVE if it lacks a valid as-of clock, contains gaps beyond policy, or relies on an unfinished bar where a closed bar is required.

## 4. Options / OI / gamma metrics

### 4.1 Positioning

- Total Call OI and Put OI.
- Put/Call OI ratio with exact expiry universe.
- OI concentration by strike and distance from spot.
- Largest Call/Put OI levels.
- OI changes only across comparable snapshots.
- Expiry-by-expiry concentration and aggregate concentration.
- Data coverage by strike and field.

### 4.2 Greeks and gamma

- Net GEX and gross Call/Put GEX.
- Gamma by strike and expiry.
- Gamma flip level and calculation version.
- Positive/negative gamma regime estimate.
- Wall distance in absolute price, basis points and ATR units.
- Expiry contribution to aggregate GEX.
- Coverage of underlying price, DTE, IV, OI and gamma inputs.

A GEX estimate is a model output, not an exchange-certified dealer inventory number. Its assumptions and sign conventions must be recorded.

### 4.3 Wall interaction event model

For each Call/Put wall interaction:
- Wall snapshot and expiry.
- Wall price and price basis.
- Event time and first-touch time.
- OHLC evidence: wick, close, acceptance or rejection.
- Pre-event path and volatility.
- Post-event outcome horizons (e.g. 5m, 15m, 30m, 60m).
- MFE / MAE after event.
- Whether the wall moved between snapshots.
- Counter-evidence and quality flags.

Do not infer “dealer defended the wall” as fact. Store the observable reaction and a separately labelled hypothesis.

## 5. News and macro reaction

For each event:
- Event identity and phase.
- Published timestamp and actual event timestamp.
- Actual, forecast, previous and revised previous values.
- Source and revision sequence.
- Price reaction at fixed horizons.
- DXY / real-yield changes when valid.
- Pre-event volatility and trend regime.
- Whether the market was already positioned or moving before the event.

Evaluate PRE-event and POST-event strategies separately. Avoid using revised values in a backtest that simulates the initial release.

## 6. Trade-plan performance metrics

Use broker-confirmed and paper-path cohorts separately.

### 6.1 Plan funnel

- Plans created.
- Plans published.
- Plans triggered.
- Plans invalidated before entry.
- Plans expired without entry.
- Plans with OHLC entry touch.
- Plans with broker order acknowledgement.
- Plans with broker deal fill.
- Plans partially filled.
- Plans fully filled.
- Plans closed.
- Plans with unresolved reconciliation.

### 6.2 Outcome metrics

| Metric | Definition |
|---|---|
| Win rate | Profitable completed trades / completed trades; always show sample size |
| Expectancy | Mean net R per completed trade |
| Profit factor | Gross profit / absolute gross loss |
| Net P&L | Realized profit less commissions, swaps and fees |
| Realized R | Net realized P&L divided by the pre-defined initial risk amount |
| MAE / MFE | Maximum adverse / favorable excursion from actual entry |
| Holding time | First confirmed fill to final close |
| Fill ratio | Filled volume / requested volume |
| Slippage | Actual average fill vs decision/reference price, side-aware |
| Partial close ratio | Closed volume / initial filled volume |
| Target attribution | Broker deals matched to planned TP level |
| Stop-out rate | Broker-confirmed stop-out reason, separate from planned SL |
| Reconciliation rate | Positions whose event projection agrees with broker snapshot |

Do not use current floating P&L as realized outcome. Do not treat an OHLC TP touch as a completed profitable trade.

### 6.3 OHLC ambiguity

If one OHLC bar crosses both the stop and a target, the order of events is unknown from that bar. Mark the outcome AMBIGUOUS unless lower-timeframe or tick evidence resolves the sequence. Never choose the favourable ordering by default.

## 7. Forecast quality

For a probability forecast p and binary outcome y:

- Brier score: mean squared probability error.
- Log loss: penalizes confident wrong forecasts.
- Calibration: observed frequency vs forecast probability bins.
- Reliability curve and calibration slope/intercept.
- Coverage: fraction of eligible decisions for which a forecast was issued.
- Sharpness: distribution of probabilities, interpreted only alongside calibration.

A label called “confidence 80%” is not an 80% event probability unless the model is calibrated on a representative out-of-sample cohort.

Use baselines:
- No-skill / base-rate forecast.
- Simple price-only baseline.
- Existing production decision version.
- Options-enhanced decision version.

## 8. Cohort analysis

Segment outcomes by:
- Asia / London / New York session.
- Weekday and event day.
- Trend / range / high-volatility / squeeze regime.
- Positive / negative / near-zero gamma estimate.
- Distance to Call/Put Wall.
- OI snapshot freshness and completeness.
- Basis quality.
- News catalyst class and event phase.
- Source availability / degraded status.
- Strategy and model version.
- Order type and broker execution mode.

Avoid slicing into cohorts too small to support statistical conclusions. Always show N and confidence intervals.

## 9. Research protocol

1. Freeze the hypothesis before evaluating.
2. Define the feature, target and time horizon.
3. Define inclusion/exclusion criteria.
4. Reconstruct point-in-time features only from observations received by the decision time.
5. Split data chronologically; do not random-shuffle time series.
6. Use walk-forward or rolling-origin evaluation.
7. Apply an embargo/purge around overlapping labels where needed.
8. Keep a final untouched out-of-sample period.
9. Compare against a simple baseline.
10. Record all tested variants to control selection bias.
11. Evaluate net costs and realistic execution assumptions.
12. Promote only after shadow evaluation and documented approval.

## 10. Leakage and bias controls

- Never use a future revised macro value in a historical pre-release decision.
- Never use a later options snapshot to reconstruct an earlier wall.
- Never infer a fill from a price touch.
- Never use the final state of a plan as if it were known at plan creation.
- Never calculate source freshness from retrieval time alone.
- Never let a later bar correction rewrite the original as-of decision record.
- Avoid using the same sample to tune and claim out-of-sample performance.
- Keep synthetic test data separate from live model league results.

## 11. Recommended dashboards

### A. Data Reliability
- Latest source age and expected cadence.
- Missing/stale/partial rates.
- Provider error rate and latency.
- Basis mismatch and expiry coverage.
- Failed persistence writes and schema preflight.
- Raw observation count and archive backlog.

### B. Market Intelligence
- Price path and OHLC coverage.
- OI / GEX / IV snapshot coverage.
- Wall interactions and subsequent returns.
- Regime transitions.
- News reaction by horizon.

### C. Trade Plan Funnel
- Created → published → triggered → paper touch → broker order → fill → partial close → close.
- Invalidated/expired plans.
- Event-to-projection lag.
- Reconciliation flags.

### D. Performance and Model Quality
- Expectancy / profit factor / net R.
- MAE/MFE and holding time.
- Brier / log loss / calibration.
- Results by session, regime and source quality.
- Model version comparison and sample counts.

### E. Delivery Operations
- Outbox backlog and lease age.
- Send success/failure by channel.
- Duplicate suppression.
- Recipient authorization failures.
- Lifecycle alert latency.

## 12. Acceptance criteria for research readiness

A research dataset is not ready until:
- 100% of decision rows have an as-of timestamp and version.
- Every derived feature links to source observations.
- Missing data is explicit.
- The price basis is recorded.
- Event time and received time are distinct.
- Labels have a defined horizon and resolution method.
- Ambiguous OHLC sequences are excluded or explicitly labelled.
- Broker outcomes are sourced from deal events or labelled snapshot-only.
- Dataset extraction can be repeated and returns the same cohort.
