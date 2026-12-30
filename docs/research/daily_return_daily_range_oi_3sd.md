# Daily Return vs Daily Range × Open Interest × 3σ

**Research status:** design specification / not production signal  
**Research date:** 2026-12-30 (ICT)  
**Primary market:** COMEX Gold Futures (GC) and XAU/USD CFD/spot, kept as separate price series  
**Related modules:** Twelve Data OHLCV, CME Volume & OI, QuikStrike options OI, volatility profile, OI intelligence, point-in-time controls

---

## 1. Executive summary

This research asks whether the relationship between **signed daily return**, **unsigned daily range**, and **changes in open interest (OI)** contains useful information about Gold market participation and volatility regimes, and how to display extreme observations using a defensible three-standard-deviation framework.

The key design decision is to avoid treating these as interchangeable measurements:

1. **Daily Return** measures the net direction and magnitude from one completed session reference to the next.
2. **Daily Range** measures the excursion inside the session. A large range can finish near its open or prior close; it is not necessarily a large directional return.
3. **Open Interest** measures contracts that remain open. Its change can contextualize participation/position reduction, but does not reveal which side initiated, who owns the positions, or whether the activity was bullish or bearish.
4. **3σ Daily Return** is a time-series anomaly score for signed returns.
5. **3σ Daily Range** is a separate anomaly score for positive range/true-range observations. It should normally be one-sided.
6. **OI-change z-score** is a time-series anomaly score for OI changes on a correctly matched product/contract/expiry/strike/right.
7. **OI-weighted Strike 3SD** is a cross-sectional dispersion of strikes weighted by OI. It is not daily return volatility and not a daily range band.
8. **IV-implied expected move** is a forward-looking option-implied estimate over a stated DTE horizon. It is neither historical daily 3σ nor OI-weighted strike dispersion.

The first visualization should be a **Daily Return × Daily Range map with OI context and independent return/range anomaly bands**. The chart should identify sessions with unusually large movement, distinguish trend-like sessions from two-way sessions, and show whether OI expanded or contracted. It must not translate an OI increase into “new longs”, “new shorts”, “short covering” or “long liquidation”.

**Current implementation recommendation:** document and validate the data contract first. Do not turn this into a live directional score until daily session aggregation, historical trade-date OI, source timing, and out-of-sample tests are available.

## 2. Research questions and testable hypotheses

### Q1 — Does a large daily range imply a large daily return?

No. Range is an unsigned measure; return is signed and depends on the start/end prices. A session can travel far in both directions and finish near its starting price. The system should therefore keep:
- signed close-to-close return;
- open-to-close return;
- opening gap / close-to-open return;
- high-low range;
- true range;
- close location within the session range.

A useful derived measure is **range efficiency**: the fraction of the session's total excursion that remains as net close-to-close displacement. Low efficiency with a large range is a candidate two-way/rotation day; high efficiency is more consistent with directional follow-through. This remains descriptive until tested against later outcomes.

### Q2 — Does OI rise when price rises mean new longs are entering?

Not necessarily. Every open futures contract has both a long and a short side. OI counts the open contract once; it does not identify the initiating side or the owner. Price up + OI up is therefore labelled **price appreciation with OI expansion**, not “long build”. The equivalent rule applies to price down + OI up.

### Q3 — Does OI explain or predict daily volatility?

Potentially, but the relationship is empirical and market-dependent. The literature does not support a universal rule:

- Bessembinder & Seguin (1993) examine eight physical and financial futures markets. Their abstract reports that unexpected volume shocks have a larger impact on volatility than forecastable activity, and that larger open interest was associated with lower volatility in their sample. This supports testing OI as a market-depth proxy, not assuming the same coefficient for Gold or every regime.
- Liu & Wang (2015), using minute data from Chinese commodity futures, report weak influence of OI on absolute-return volatility and volume, while absolute return and volume are strongly related in their sample. This is a useful counterexample to a universal “OI predicts volatility” assumption.
- Bessembinder & Seguin (1992) study futures-trading activity and stock-price volatility; their result distinguishes expected from unexpected futures volume. It should not be interpreted as direct evidence that GC options OI predicts Gold futures returns.

The implication is to test **lagged and unexpected OI changes** separately from OI level and trading volume, then measure incremental out-of-sample value for Gold. OI should be tested as an explanatory feature alongside price-only and volume controls, not assumed to reduce or increase volatility in every regime.

### Q4 — Is a ±3σ event truly a 0.27% event?

Only under a normal-distribution approximation. For a Gaussian variable, approximately 99.73% of observations fall within ±3σ, leaving about 0.27% in both tails combined. Financial returns exhibit heavy tails, volatility clustering and time-varying distributions, so this is not a calibrated probability for XAUUSD. The chart should call it a **3σ model threshold** or **historical anomaly**, not “a 99.7% certainty event”.

### Q5 — Can one chart combine futures OI and options OI?

It can display them side by side, but must preserve their separate data domains:
- **Futures OI:** by GC delivery month and CME trade date; volume and OI change are daily exchange statistics.
- **Options OI:** by option root/product, expiration, strike and call/put right, with an explicit source OI as-of date. Options OI is not a substitute for futures OI and should not be pooled across expiries without an explicit aggregation/roll methodology.

## 3. Definitions and canonical formula set

All calculations use completed observations only. Prices must belong to one declared instrument and session definition.

### 3.1 Session and trade-date convention

**Do not use UTC midnight as the Gold daily boundary.** Gold trades across calendar days and has a daily maintenance break. A “day” must be identified using a venue/session calendar.

The codebase already has a DST-aware calendar:
- **CME_GC** uses America/Chicago and models the regular GC Globex session with the daily break.
- **EXNESS_XAUUSD** uses America/New_York and models the CFD session.
- **GOLD_COMPOSITE** is a composite availability intersection. It is not a substitute for a CME GC trade-date definition.

For a GC futures daily series, the authoritative key should be **CME trade date + delivery month**. Prefer the official CME trade date / settlement record when available. If daily OHLC is derived from intraday bars, aggregate by the GC session calendar and reconcile the date against CME's trade-date convention.

For XAU/USD CFD, use its own source/broker session boundary. Do not silently combine CFD daily return with GC daily OI if their sessions differ. A combined chart must show both trade dates and the alignment policy.

The calendar is DST-aware in code; do not hard-code a fixed UTC or ICT rollover. Holidays and early closes must be supplied by the venue calendar and verified against official notices.

### 3.2 Daily returns

Let Oₜ,Hₜ,Lₜ,Cₜ be the open, high, low and close for completed trade date t, and Cₜ₋₁ the previous completed session close.

**Close-to-close log return (primary signed return):**

\[
r^{cc}_t=\ln\left(\frac{C_t}{C_{t-1}}\right)
\]

For display, simple percentage return may also be shown:

\[
R^{cc}_t=100\left(\frac{C_t}{C_{t-1}}-1\right)
\]

**Open-to-close return:**

\[
r^{oc}_t=\ln\left(\frac{C_t}{O_t}\right)
\]

**Opening gap / close-to-open component:**

\[
r^{gap}_t=\ln\left(\frac{O_t}{C_{t-1}}\right)
\]

These components reconcile:

\[
r^{cc}_t=r^{gap}_t+r^{oc}_t
\]

This decomposition helps separate a session move that occurred before the session open from movement during the session. For a nearly continuous Gold market, the “gap” is still defined by the selected session boundary; it is not automatically an exchange overnight closure.

### 3.3 Daily range

**High-low absolute range:**

\[
HL_t=H_t-L_t
\]

**High-low range normalized by prior close:**

\[
HL\%_t=100\frac{H_t-L_t}{C_{t-1}}
\]

**True Range (includes gaps):**

\[
TR_t=\max\left(H_t-L_t,\ |H_t-C_{t-1}|,\ |L_t-C_{t-1}|\right)
\]

**Normalized True Range:**

\[
TR\%_t=100\frac{TR_t}{C_{t-1}}
\]

Use TR% as the primary session-excursion size for the Daily Return × Range map because it includes a discontinuity from the prior close. Keep HL% visible as a second, explicitly labelled measure.

**Close Location Value (CLV):**

\[
CLV_t=\frac{2C_t-H_t-L_t}{H_t-L_t}, \quad H_t>L_t
\]

CLV lies between −1 and +1. Near +1 means the session closed near its high; near −1 means it closed near its low; near zero means the close was around the range midpoint. If Hₜ=Lₜ, CLV is unavailable.

**Range efficiency (descriptive):**

\[
RE_t=\frac{|C_t-C_{t-1}|}{TR_t}
\]

Also retain the signed version:

\[
SRE_t=\frac{C_t-C_{t-1}}{TR_t}
\]

Do not call this “trend probability”. It is a compact measure of net displacement relative to the observed true range; values may need clipping/quality handling if bad session boundaries or price data create inconsistent observations.

### 3.4 OHLC-based realized-volatility estimators

These are estimators of variance/volatility, not directional indicators. Compute them over a rolling set of valid sessions and retain their method labels.

Let oₜ=ln(Oₜ/Cₜ₋₁), cₜ=ln(Cₜ/Oₜ), hₜ=ln(Hₜ/Oₜ), lₜ=ln(Lₜ/Oₜ).

**Parkinson (high-low only):**

\[
\widehat{\sigma}^2_{PK,t}=
\frac{1}{4\ln 2}\left[\ln\left(\frac{H_t}{L_t}\right)\right]^2
\]

A rolling estimate averages the per-session variance terms. It is efficient under its continuous, zero-drift assumptions, but does not model an opening gap.

**Garman–Klass (OHLC):**

\[
\widehat{\sigma}^2_{GK,t}=
\frac{1}{2}[\ln(H_t/L_t)]^2
-(2\ln2-1)[\ln(C_t/O_t)]^2
\]

It uses more OHLC information than Parkinson but relies on restrictive assumptions, including no opening jump and zero drift in its standard formulation.

**Rogers–Satchell (allows drift):**

\[
\widehat{\sigma}^2_{RS,t}=
\ln(H_t/O_t)\ln(H_t/C_t)
+\ln(L_t/O_t)\ln(L_t/C_t)
\]

This allows non-zero drift in the intraday path; it does not by itself add a separate overnight/gap component.

**Yang–Zhang (multi-period OHLC; recommended research baseline):**

\[
\widehat{\sigma}^2_{YZ}=
\widehat{\sigma}^2_o+
k\widehat{\sigma}^2_c+
(1-k)\overline{\sigma^2_{RS}}
\]

where σ²ₒ is the sample variance of oₜ, σ²c is the sample variance of cₜ, σ²RS is the average Rogers–Satchell component, and

\[
k=\frac{0.34}{1.34+\frac{n+1}{n-1}}
\]

for a sample of n sessions (require n>1). Use the exact published convention when implementing; test against a trusted reference implementation. Yang–Zhang is attractive for this use because it accounts for drift and opening jumps in a multi-period estimate.

Shu & Zhang (2006) show estimator differences become material when returns include opening jumps or large drift. No single OHLC estimator should be assumed universally best. Compare PK, GK, RS and YZ against close-to-close realized variance on the actual Gold data.

### 3.5 3σ for daily returns

For a rolling window of N previous completed sessions, **exclude the current session**:

\[
\mu^{r}_{t-1,N}=\frac{1}{N}\sum_{i=t-N}^{t-1}r^{cc}_i
\]

\[
\sigma^{r}_{t-1,N}=
\sqrt{\frac{1}{N-1}\sum_{i=t-N}^{t-1}(r^{cc}_i-\mu^{r}_{t-1,N})^2}
\]

\[
z^{r}_t=\frac{r^{cc}_t-\mu^{r}_{t-1,N}}{\sigma^{r}_{t-1,N}}
\]

Flag a positive/negative 3σ return only when |zᵣₜ|≥3, the window is complete and σ>0. Display the historical mean and standard deviation, window length, model distribution assumption and as-of time.

A log-return price envelope can be calculated as:

\[
C^{(3\sigma)}_{\text{lower/upper}}=
C_{t-1}\exp(\mu^r_{t-1,N}\mp3\sigma^r_{t-1,N})
\]

This is a historical return-distribution envelope, not an option-implied expected move and not a guaranteed intraday boundary.

### 3.6 3σ for daily range

Range is positive and usually skewed. A symmetric −3SD/+3SD band on raw range can produce an impossible negative lower range and is not the preferred display.

Recommended transformed observation:

\[
x^{TR}_t=\ln(TR\%_t)
\]

Calculate the rolling mean and standard deviation from prior completed sessions only, then:

\[
z^{TR}_t=\frac{x^{TR}_t-\mu^{TR}_{t-1,N}}{\sigma^{TR}_{t-1,N}}
\]

The primary range anomaly is one-sided:

\[
z^{TR}_t\geq3
\]

Also report empirical rolling 95th/99th/99.5th percentiles and a robust median/MAD score. The 3σ threshold is a model diagnostic; the empirical percentile is a historical rank. Both require enough valid observations and should be shown separately.

### 3.7 OI levels and daily OI change

For a **futures contract month** m:

\[
\Delta OI_{m,t}=OI_{m,t}-OI_{m,t-1}
\]

\[
\Delta OI\%_{m,t}=
100\frac{OI_{m,t}-OI_{m,t-1}}{OI_{m,t-1}}
\]

where both observations refer to consecutive valid CME trade dates for the same delivery month. Do not compare different delivery months as if they were the same contract. If building a total-market series, document how all listed months are aggregated and how month roll/contract expiry is handled.

For **options**, the immutable series key is:

\[
(\text{root/product},\ \text{expiration},\ \text{strike},\ \text{right})
\]

where right is Call or Put. Calculate daily changes only between two observations with matching keys and verified source trade-date/as-of metadata:

\[
\Delta OI_{j,t}=OI_{j,t}-OI_{j,t-1}
\]

Call OI and Put OI must remain separate. Expired contracts, changed roots, adjusted contracts, missing strikes and expiry rolls are not zero observations; they are NOT_COMPARABLE or MISSING.

The source must identify the **OI effective trade date**. captured_at is the time the system downloaded a snapshot; it is not evidence of when the OI became effective.

**CME reporting-lag rule:** CME's settlements documentation states that the regular settlements page and Preliminary / Final Pre-Clearing files show the previous trade day's OI, even when the displayed trade date and volume refer to the current day. The Final Post-Clearing file for NYMEX/COMEX is the report type that contains the most recent trade date's OI. Store this report type and effective OI date; never infer the OI date from the price date or download timestamp. The exact source/product report contract must be checked before mapping this CME rule to a QuikStrike-delivered options snapshot.

### 3.8 OI change z-score

For the same stable futures or options series j, compare daily OI change with that series' own prior history:

\[
z^{OI}_{j,t}=
\frac{\Delta OI_{j,t}-\mu^{\Delta OI}_{j,t-1,N}}
{\sigma^{\Delta OI}_{j,t-1,N}}
\]

Also compute a robust alternative:

\[
z^{OI,robust}_{j,t}
=0.6745\frac{\Delta OI_{j,t}-\operatorname{median}(\Delta OI)}
{\operatorname{MAD}(\Delta OI)}
\]

If MAD or standard deviation is zero, the score is unavailable. Keep absolute ΔOI, percentage ΔOI, prior OI base, sample count and score together; percentages on tiny prior OI bases can be misleading.

For options, a 3σ alert should be generated per stable series and then clustered by expiration/strike region. Do not count every strike as an independent market event. A chain may contain hundreds of related tests, so multiple-comparison and clustering rules are required.

### 3.9 Distinguish the four different “3SD” concepts

| Label | What is being measured | Interpretation |
|---|---|---|
| DAILY_RETURN_3SD | Time-series standard deviation of signed daily returns | Unusually large up/down session close-to-close move |
| DAILY_RANGE_3SD | Time-series anomaly in positive daily range/true range | Unusually large session excursion |
| OI_CHANGE_3SD | Time-series anomaly in daily OI change for the same stable contract/series | Unusually large open-interest expansion/contraction; not directional |
| OI_WEIGHTED_STRIKE_3SD | Cross-sectional strike dispersion weighted by Call+Put OI | Where current OI is distributed across strikes; not historical daily volatility |
| IV_EXPECTED_MOVE | Underlying price × implied volatility × square-root time to expiry | Forward-looking option-implied move over a stated expiry horizon |

Never label all of them simply 3SD. The chart, data object and report must carry the full metric name and its calculation window/horizon.

## 4. Daily Return × Daily Range × OI interpretation matrix

Use a two-dimensional market map:
- X axis: signed close-to-close daily return (%).
- Y axis: normalized True Range (%), optionally logarithmic for statistical fitting.
- Marker size: capped or square-root-scaled absolute daily ΔOI (state the contract universe used).
- Marker color: OI expansion/contraction, with a separate anomaly border when OI_CHANGE_3SD passes.
- Marker label: trade date; tooltip includes OHLC, gap, open-close return, H/L%, TR%, CLV, range efficiency, volume, OI as-of date and source quality.

The four quadrants are **descriptive contexts**, not trading signals:

| Return | Range | OI change | Desk label |
|---|---|---|---|
| Positive / large | Large | Positive | Up session with range expansion and OI expansion |
| Negative / large | Large | Positive | Down session with range expansion and OI expansion |
| Small net move | Large | Positive or negative | Two-way / high-excursion session; inspect CLV, path and auction |
| Small net move | Small | Positive | Quiet session with OI expansion; participation changed while price stayed contained |
| Any | Any | Negative | OI contraction; open positions reduced on net, side and participant unknown |

Use CLV and SRE to distinguish:
- large range + close near high/low + high range efficiency: session direction persisted into the close;
- large range + close near midpoint + low range efficiency: large two-way excursion without much net displacement;
- small range + small return: compression/balance;
- small range + large return should trigger a data-quality/session-boundary review because it may be unusual or indicate a bad high/low/open/close series.

Do not infer “new longs”, “new shorts”, “short covering” or “long liquidation” from the quadrants alone. An increase in OI means the total number of open contracts increased; every open futures contract still has a long and a short side.

## 5. Recommended visualization set

### Image A — Daily Return vs Daily Range × OI

A 2D scatter plot with:
- X = daily close-to-close return %;
- Y = daily TR%;
- marker size = normalized absolute ΔOI;
- marker color = OI change sign;
- ring/outline = 3σ OI-change anomaly;
- vertical bands = rolling return ±1/±2/±3σ;
- horizontal line = rolling one-sided 3σ range threshold;
- tooltip = full price path, volume, OI trade date, source freshness and history count.

A second mode should use HL% instead of TR% to expose the contribution from the selected session's opening gap. The chart must clearly state which mode is active.

### Image B — Daily 3σ Monitor

Three synchronized but independent panels:
1. Signed return and DAILY_RETURN_3SD thresholds;
2. Positive TR% / log-TR and one-sided DAILY_RANGE_3SD threshold;
3. Futures OI and options OI-change anomaly timeline, each on its own data clock.

### Image C — Options OI Change Heatmap

- Y = strike;
- X = verified OI trade date;
- separate tabs for Call and Put;
- cell value = ΔOI, ΔOI% or OI_CHANGE_3SD;
- expiration is a filter, never silently pooled;
- mark source as-of date and delay;
- missing/expired/unmatched rows display blank/unknown, never zero.

### Image D — Contract/Expiry Roll Monitor

Show:
- GC active and deferred contract OI shares;
- individual delivery-month OI changes;
- front-to-next month migration context;
- options expiry and DTE;
- roll/expiry events and comparability flags.

This prevents an expiry roll or a change in active contract from being misread as a large organic OI expansion/contraction.

## 6. Data and provenance requirements

Every observation needs these fields or an equivalent auditable record:

| Domain | Required metadata |
|---|---|
| Price | symbol, venue/feed, session profile, trade date, O/H/L/C, close/settlement definition, source timestamp, completed flag |
| Range | formula/version, normalization denominator, window, source OHLC snapshot |
| Return | return type (CC, OC, GAP), close definition and session pair |
| Futures OI | root, delivery month, CME trade date, source report type (PRELIMINARY, FINAL_PRE_CLEARING, FINAL_POST_CLEARING), OI as-of date |
| Options OI | product/root, expiry, strike, right, OI as-of trade date, source observation timestamp, OI status and row quality |
| Statistical score | feature name, window, observations, mean, SD/MAD, transform, as-of time, estimator version |
| Basis | futures/CFD basis value, source timestamps, alignment status and historical anchor |

UNKNOWN, MISSING, STALE, NOT_COMPARABLE, and true zero are separate states.

## 7. Current codebase and Production data audit (2026-12-30)

### Existing code

- src/market_calendar.py already has DST-aware CME_GC and EXNESS_XAUUSD profiles. CME_GC uses the Chicago clock and the daily maintenance break. The composite profile is an availability intersection; it should not define both GC and CFD daily returns.
- src/ohlcv_store.py stores only m5, m15, h1 and h4; it does not define a d1 warehouse timeframe.
- The live snapshot's data clock reports D1 OHLC as SKIPPED, while M5/M15/H1/H4 were available.
- src/volatility_profile_chart.py::_oi_weighted_sd_levels() computes a cross-sectional OI-weighted strike mean and dispersion. Its OI 1SD/2SD/3SD are not time-series daily-return/range volatility.
- src/oi_sd_memory.py::_compute_levels() uses IV × square-root(DTE) for its base expected 1SD, then projects 1/2/3SD around live price. It can use OI strike dispersion as a fallback when IV/DTE are unavailable. This is not a historical daily 3σ model.
- src/oi_intelligence.py builds snapshot-to-snapshot OI changes and labels the interval; history_delta_1h is a backward-compatible alias and is not guaranteed to mean exactly one hour. It is not a substitute for daily trade-date OI.
- src/cme_volume_oi.py correctly describes CME Gold Volume/OI as a daily/final-or-preliminary reference, not an intraday feed.
- src/options_data_quality.py treats missing as unknown and has an OI-SD gate requiring at least three paired strike/Call OI/Put OI rows. This is a snapshot sufficiency check, not a historical-series sufficiency check.

### Live coverage observed on 2026-12-30

Read-only Supabase checks found the following market_ohlcv coverage:

| Series | Bars | Closed bars | First observed bar | Latest observed bar |
|---|---:|---:|---|---|
| XAUUSD H1 | 521 | 520 | 2026-11-24 16:00 UTC | 2026-12-30 14:00 UTC |
| XAUUSD H4 | 448 | 447 | 2026-08-17 01:00 UTC | 2026-12-30 12:00 UTC |
| XAUUSD M15 | 590 | 589 | 2026-12-20 23:15 UTC | 2026-12-30 14:30 UTC |
| XAUUSD M5 | 734 | 733 | 2026-12-27 23:05 UTC | 2026-12-30 14:30 UTC |

This is insufficient to claim a complete 60/120/250-session daily OI/return study. H4 reaches further back than H1 but is still not a verified full daily-session series. The provider's D1 field was explicitly marked SKIPPED in the inspected live snapshot.

The inspected OI stores contained 191 oi_exposure_snapshots from 2026-12-27 through 2026-12-30, with 188 distinct dynamic contract labels. options_flow_snapshots also covered only this recent period; the contract text includes changing DTE/price context, so it is not a stable daily series key by itself. The inspected options data clock declared OI EOD_DELAYED with no explicit as_of trade date. The capture timestamp is therefore not enough to reconstruct an effective daily OI history.

**Current readiness decision:** daily OHLC can be researched after a session aggregation specification and data-completeness checks; daily OI 3σ must remain INSUFFICIENT_HISTORY / AS_OF_UNKNOWN until the source trade date and a longer matched history are captured. Do not backfill or infer missing OI dates from snapshot capture times.

No production raw strike rows, OI payloads, specific strike-level GEX values or recipient data are included in this public research document. Raw options data and OI-derived payloads remain in Supabase per the existing storage policy.

## 8. Recommended implementation sequence

### Phase 0 — Data contract (must pass first)

1. Define separate CME_GC trade-date and EXNESS_XAUUSD CFD session aggregators.
2. Define the GC close reference as official settlement or final session close; persist which one was used. Never mix settlement close with arbitrary last price without a label.
3. Add D1 as a derived, versioned aggregate from completed intraday bars only after all session intervals pass completeness and holiday checks, or ingest a licensed official daily settlement/OHLC series.
4. Add explicit trade_date, oi_as_of_trade_date, oi_report_type, source_observed_at and retrieved_at for each OI observation.
5. Preserve futures OI and options OI as separate datasets; make expiry/contract keys stable.
6. Reject incomplete sessions, missing OHLC, duplicated bars, future timestamps, unexplained gaps, wrong contract roll, and OI snapshots with unknown as-of dates.

### Phase 1 — Deterministic metrics

1. Implement daily CC/OC/gap returns, HL%, TR%, CLV and range efficiency.
2. Implement PK/GK/RS/YZ range estimators with reference tests.
3. Implement prior-window return z-scores and one-sided range anomaly scores.
4. Implement futures OI and per-option-series OI deltas on matched trade dates.
5. Add robust OI-change z-scores and absolute/% changes with low-base protections.
6. Unit-test DST boundaries, daily break, Friday/Sunday transitions, US holiday closures, early closes, and missing/duplicate bars.

### Phase 2 — Visualization and research replay

1. Build Daily Return × Daily Range × OI scatter.
2. Build daily Return/Range 3σ monitor.
3. Build options Call/Put OI-change heatmap by verified trade date and expiry.
4. Build contract-roll monitor.
5. Add tooltips with provenance, source time, observation count and data-quality state.
6. Keep all four 3SD concepts separately labelled.

### Phase 3 — Empirical testing

Test whether lagged daily OI level/change adds information beyond price-only and volume controls for:
- absolute close-to-close return;
- TR% / HL%;
- Parkinson/GK/RS/YZ realized variance;
- probability of next-session range expansion;
- continuation vs reversal after a high-range session.

Use a time-ordered design:
1. Point-in-time join only; all predictors must have been available by the forecast timestamp.
2. Compare price-only baseline, price + volume, price + futures OI, price + options OI, and the full model.
3. Add OI feature families one at a time (ablation); do not combine all OI signals into one score before their incremental value is established.
4. Use chronological train/validation/test or walk-forward folds, with purge/embargo where label windows overlap.
5. Report Spearman/Pearson correlation as descriptive only; evaluate out-of-sample forecast loss, rank information coefficient, calibration and tail breach rates.
6. Account for serial dependence / volatility clustering with block bootstrap or HAC errors where appropriate.
7. Control for expiry, contract roll, time of week, macro-event days and source delays.
8. Reject improvements that vanish out-of-sample, depend on one crisis window, or are smaller than realistic transaction costs.

### Phase 4 — Production gate

- Do not add these values to directional bias or trade permission until the OOS test shows stable incremental value.
- The first production release is descriptive/observability only.
- Missing OI trade date or insufficient history must display INSUFFICIENT_DATA, not zero z-score.
- A 3σ breach must not trigger an automatic buy/sell.
- Keep price/range evidence separate from options positioning and do not use OI as an aggressor-flow substitute.

## 9. Minimum data sufficiency policy (proposed)

| Metric | Minimum to display | Preferred research history |
|---|---:|---:|
| Current session OHLC range/return | One complete, quality-checked session pair | — |
| 20-session descriptive average range | 20 complete sessions | 60+ |
| Rolling daily return/range z-score | 60 valid sessions; label preliminary | 120–250+ |
| Robust range percentile | 60 valid sessions; label preliminary | 250+ |
| OI daily change for one series | Two consecutive matched trade-date observations | 60–120+ daily observations |
| OI-change 3σ / robust score | 60 matched observations; still research-only | 120–250+ |
| Contract/expiry rollover analysis | Complete contract calendar and paired OI dates | Multiple roll cycles |

These are initial engineering gates, not universal statistical laws. The sample requirement must be revised based on measured stability, tails and effective sample size.

## 10. Research conclusions so far

1. Daily Return and Daily Range must be separate axes. A large range is not proof of a large directional return.
2. OI adds a participation/market-depth dimension, but its unsigned nature prevents direction labels.
3. A daily return 3σ, daily range 3σ and OI-change 3σ answer different statistical questions.
4. The existing chart's OI-weighted strike SD and the existing IV×√DTE expected-move levels are separate constructs and should be relabelled accordingly.
5. The current production history does not yet support a robust daily OI 3σ backtest. It supports a design specification and a data-capture backlog, not a live signal.
6. The most defensible next step is to establish a correct session/trade-date data contract and store historical OI effective dates, then run point-in-time walk-forward research.

## 11. Literature and official data references

- Parkinson, M. (1980), “The Extreme Value Method for Estimating the Variance of the Rate of Return”, The Journal of Business, 53(1), 61–65. [DOI: 10.1086/296071](https://doi.org/10.1086/296071) · [RePEc record](https://econpapers.repec.org/RePEc:ucp:jnlbus:v:53:y:1980:i:1:p:61-65).
- Yang, D. & Zhang, Q. (2000), “Drift-Independent Volatility Estimation Based on High, Low, Open, and Close Prices”, The Journal of Business, 73(3), 477–491. [DOI: 10.1086/209650](https://doi.org/10.1086/209650) · [RePEc record and abstract](https://ideas.repec.org/a/ucp/jnlbus/v73y2000i3p477-91.html).
- Shu, J. & Zhang, J. E. (2006), “Testing range estimators of historical volatility”, Journal of Futures Markets, 26, 297–313. [DOI: 10.1002/fut.20197](https://doi.org/10.1002/fut.20197).
- Cont, R. (2001), “Empirical properties of asset returns: stylized facts and statistical issues”, Quantitative Finance, 1, 223. [DOI: 10.1088/1469-7688/1/2/304](https://doi.org/10.1088/1469-7688/1/2/304).
- Bessembinder, H. & Seguin, P. J. (1992), “Futures-Trading Activity and Stock Price Volatility”, The Journal of Finance, 47(5), 2015–2034. [RePEc record](https://econpapers.repec.org/RePEc:bla:jfinan:v:47:y:1992:i:5:p:2015-34).
- Bessembinder, H. & Seguin, P. J. (1993), “Price Volatility, Trading Volume, and Market Depth: Evidence from Futures Markets”, Journal of Financial and Quantitative Analysis, 28(1), 21–39. [DOI: 10.2307/2331149](https://doi.org/10.2307/2331149) · [ASU research record and abstract](https://asu.elsevierpure.com/en/publications/price-volatility-trading-volume-and-market-depth-evidence-from-fu).
- Liu, X. & Wang, S. (2015), “Study on the intraday pattern and the dynamic correlation among return, volume and open interest — evidence from Chinese commodity futures markets”, Journal of Systems Science and Complexity, 28, 156–174. [DOI: 10.1007/s11424-015-2059-y](https://doi.org/10.1007/s11424-015-2059-y). The authors report weak influence of OI on absolute-return volatility and volume in their sample; this result is not assumed to transfer directly to COMEX Gold.
- CME Group, [Open Interest](https://cmegroup.com/education/lessons/open-interest).
- CME Group, [Volume and Open Interest columns explained](https://cmegroup.com/market-data/volume-open-interest/about.html).
- CME Group, [About Settlements — trade date, settlement, volume and OI timing](https://cmegroup.com/trading/about-settlements.html).
- CME Group, [Gold Futures Overview and Globex hours](https://cmegroup.com/markets/metals/precious/gold.products.html).

## 12. Continuing research log

| Date | Finding | Decision / follow-up |
|---|---|---|
| 2026-12-30 | Code has OI-weighted strike SD and IV×√DTE expected-move logic, but neither is historical daily return/range 3σ. | Keep separate labels; add daily time-series metrics only after a valid daily-session history is built. |
| 2026-12-30 | Production D1 was skipped; OI source is EOD-delayed and the inspected data clock lacked explicit OI as-of. | Add D1/session aggregation and OI trade-date provenance before generating daily OI z-scores. |
| 2026-12-30 | CME OI reporting can lag the trade date depending on report type. | Persist source report type and effective OI date; do not use retrieval time as OI date. |
| 2026-12-30 | Research on range estimators shows sensitivity to drift/opening jumps; financial returns have heavy-tail and dependence issues. | Use Yang–Zhang as a candidate baseline, compare estimators empirically, and use robust/empirical range thresholds alongside Gaussian 3σ. |
| 2026-12-30 | Futures-market studies report heterogeneous OI/volatility results: one multi-market study finds higher OI associated with lower volatility, while a Chinese commodity-futures study finds OI's influence on absolute-return volatility weak. | Treat OI as a conditional explanatory variable; test lagged/unexpected changes against price-only and volume controls rather than hard-coding a universal sign. |
| 2026-12-30 | Options Model Research run 52773788723 passed its model smoke test and 5 league tests, but the real-data replay failed while paginating a Supabase PostgREST read; PostgreSQL cancelled the statement with timeout code 57014. | Do not interpret this as a model-performance result. Optimize bounded/as-of-filtered retrieval and retry strategy, then rerun the point-in-time dataset build before publishing any OI/return result. |

**Update policy:** append verified research, source findings and production-data coverage to this log. Do not append raw option payloads, strike-level OI, customer data or unverified hypotheses as facts.
