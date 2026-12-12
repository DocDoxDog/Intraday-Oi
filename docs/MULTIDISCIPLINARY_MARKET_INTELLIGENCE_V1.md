# Multidisciplinary Market Intelligence V1

**Scope:** XAUUSD / COMEX Gold analysis in Intraday-Oi  
**Status:** Merged into `main` on 12 December 2026; production data activation is pending target Supabase confirmation and GitHub Actions configuration. This is not a promoted trading edge  
**Design rule:** Every component must answer what it measures, why it matters, the horizon it operates on, what evidence it requires, and what would invalidate its interpretation.

## 1. Objective

Move from a collection of indicators to a causal, time-aware evidence system:

`SOURCE → VALIDATION → ECONOMIC TRANSMISSION → MARKET STATE → BEHAVIORAL / POSITIONING HYPOTHESES → OPTIONS & MICROSTRUCTURE → SCENARIOS → EXECUTION GATES → OUTCOMES`

The system must keep these concepts separate:

- **Market structure:** what completed OHLC bars and confirmed structural events show.
- **Market microstructure:** how trades, quotes, queue depth and cancellations change supply/demand at the order-book level.
- **Gold microeconomics:** physical-sector demand and supply, reported on monthly/quarterly horizons.
- **Futures positioning:** leveraged futures positions, including weekly CFTC categories.
- **Options positioning:** OI, Greeks and model-derived exposures, with explicit dealer-position assumptions.
- **Behavioral psychology:** testable hypotheses derived from observable behavior, never claims about hidden emotions or identities.

A label that is unavailable, stale, malformed or outside its valid horizon must not become a directional vote.

## 2. Evidence contract

Every field should be classified as one of:

1. **OBSERVED:** received from a named source with an observation/publication timestamp and units.
2. **DERIVED:** deterministic calculation from observed inputs, with formula/version and coverage.
3. **MODEL_ASSUMPTION:** required convention (for example, dealer GEX sign) that is not directly observed.
4. **HYPOTHESIS:** a possible mechanism or behavior that still requires confirmation and has explicit invalidation.
5. **UNKNOWN / STALE / PARTIAL:** missing, expired, incomplete or insufficient evidence.

Data quality and economic regime are different fields. For example, FRED `status=OK` means the data feed passed its quality check; it does not mean Gold is bullish or bearish.

## 3. Domain architecture

### 3.1 Macroeconomics — policy and cross-asset transmission

**Question:** What changed in the economic outlook or expected policy path, and did the relevant markets actually reprice?

Required causal chain:

`Actual vs Forecast vs Previous / Revisions → Growth & Inflation Interpretation → Fed Path Expectations → Nominal & Real Yields / USD → Gold Response`

Core context series in `src/macro_state.py`:

| Series | FRED ID | Role |
|---|---|---|
| 2Y Treasury | DGS2 | Nearer-term policy expectations |
| 10Y Treasury | DGS10 | Longer nominal rate context |
| 10Y TIPS real yield | DFII10 | Real opportunity-cost proxy |
| 10Y breakeven inflation | T10YIE | Inflation compensation proxy |
| Effective Fed Funds | DFF | Realized overnight policy rate |
| Broad trade-weighted USD | DTWEXBGS | Broad USD transmission |

The macro state records 5- and 20-observation changes, observation dates, age, units and direction filters. The core real-yield/USD label is eligible only when both core series are fresh, their dates are aligned, and both observation windows are available. If short and slower horizons disagree, the label is `MIXED`, not a clean directional thesis.

**Threshold caveat:** the current 5-/20-observation deadbands are transparent engineering heuristics, not statistically estimated thresholds. They must be calibrated against historical Gold data by session and regime before any interpretation is promoted.

**Instrument mapping rule:** trade/book observations must identify both the source instrument and the analyzed target symbol. Exact target-instrument flow may cast the normal microstructure vote; GC/MGC futures flow mapped to XAUUSD/CFD is labelled a cross-market proxy and receives lower weight. Unsupported or missing instrument mappings remain `UNKNOWN` and cannot vote.

**Psychology freshness rule:** M15 wall interactions remain available as historical context, but only interactions within the latest four completed M15 bars (ages 0–3; at most 45 minutes from the latest bar) may influence current trapped-side, positioning-intent and market-state hypotheses. Older wall interactions are explicitly tagged with their bar age and are not promoted to current evidence. A zero Net GEX reading is classified as near-zero/indeterminate, not negative gamma. Price-change comparisons must use the same reference basis (CFD-to-CFD or futures-to-futures).

**Event-study measurement:** `src/time_series_engine.py` uses completed M5 bars only. A bar timestamp is treated as its open time; its close is eligible only at `bar_time + 5 minutes`. Event reactions are matched by external event ID or normalized UTC event timestamp; unmatched events have no reaction data. If no completed pre-release baseline exists, the reaction remains `UNKNOWN` rather than borrowing an older pre-event close. The M5 resolution means off-grid release timestamps are measured at the nearest completed bar close, not tick-exact event prices.

**Event layer:** `src/macro_causality.py` should remain responsible for event-specific surprise and policy transmission. Compare event surprise with the pre-event policy pricing, then measure the realized cross-asset and Gold response at separate horizons. A hot CPI print does not automatically mean Gold must fall; the result depends on real-yield, USD and policy repricing, plus the prevailing regime.

**Boundary:** Macro explains the backdrop and event risk. It is not an intraday entry trigger.

### 3.2 Gold microeconomics — physical demand and supply

**Question:** Which real-world sectors are adding to or releasing physical Gold, and how persistent is that flow?

Demand categories:

- Central-bank net purchases
- Gold ETF net flows and holdings
- Bar and coin investment
- Jewellery demand
- Technology demand
- OTC investment demand

Supply categories:

- Mine production
- Recycling
- Producer hedging

The new `src/gold_economics.py` accepts normalized metric records only when each record has a numeric value, tonne unit, source name and as-of date. ETF metrics have a shorter freshness tolerance than quarterly categories. Incomplete records remain excluded; stale values remain visible for audit but are not marked usable.

**Ingestion status (feature branch):** `src/wgc_data_ingestion.py` now discovers the public WGC supply/demand chart endpoint from the official page (`fsapi.gold.org/api/v11/charts/supply-and-demand/44` as observed on 12 December 2026), validates its quarter labels and series lengths, and normalizes the latest and historical quarterly observations. It uses the public chart JSON rather than attempting to download the sign-in-gated workbook. Each ingestion receives an immutable `snapshot_id`, so later WGC revisions do not overwrite earlier vintages; this is necessary for point-in-time research and revision-aware backtests. Rows remain `snapshot_complete=false` until the exact expected row count is verified, then one completion update makes that vintage visible. The live bot filters to completed snapshots and fetches only the latest quarter metrics, not the full historical table. `scripts/ingest_wgc_gold_economics.py` is dry-run by default and writes only when passed `--apply`. The private Supabase table is defined in `supabase/migrations/20261212140000_wgc_gold_economics_observations.sql`; the live bot reads only the latest period-aligned quarter from the latest snapshot through `load_latest_gold_economics()`. The implementation is now merged into `main`; live persistence remains inactive until the additive migration is applied to the correct Intraday-Oi Supabase project and the required GitHub Actions secrets are configured.

**Activation prerequisites:** apply the additive Supabase migration to the verified Intraday-Oi Supabase project and configure GitHub Actions secrets `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY`. The weekly schedule is read-only by default; scheduled persistence requires the repository variable `WGC_GOLD_ECONOMICS_PERSIST=true`. Manual workflow dispatch is also dry-run by default; setting `persist=true` explicitly requests a write. Do not enable either persistence path until the target project, migration and secrets are verified.

**Remaining data gaps:** the separate WGC secure ETF holdings/flows API returns `unauthorized` without its authorized access path. The public quarterly chart does expose ETF demand as the change in physical holdings (tonnes), but this is not USD fund flow and does not replace weekly/monthly ETF holdings data. OTC investment demand is not separately exposed in the public chart and is not inferred as a residual. Those metrics remain `UNKNOWN`. Do not fill them with estimates or let them cast a directional vote.

**Official sources and cadences verified on 12 December 2026:**

- Historical demand/supply: [WGC Historical Demand and Supply](https://www.gold.org/goldhub/data/gold-demand-by-country). WGC states that the workbook contains quarterly and annual series from 2010 through the latest available quarter and is updated quarterly with Gold Demand Trends. The page currently links the Q3 2026 workbook (data as of 30 September 2026): [GDT Tables Q3 2026 XLSX](https://www.gold.org/download/file/21333/GDT%20Tables_Q326_EN.xlsx).
- ETF flows/holdings: [WGC Gold ETFs, Holdings and Flows](https://www.gold.org/goldhub/data/gold-etfs-holdings-and-flows). The page states that website flows/holdings are updated weekly and monthly; the downloadable workbook is monthly, usually within one week of month-end. The currently listed example is [ETF Flows November 2026 XLSX](https://www.gold.org/download/file/21458/ETF_Flows_2026-12-02.xlsx).
- The current page exposes a public quarterly chart API; the versioned workbook download presents a sign-in gate in the inspected browser session. The ingestion discovers the chart endpoint from the page HTML instead of hard-coding it. Respect WGC proprietary-rights terms and retain source URL, API response time, retrieval time, reporting period, publication date and data-as-of date separately.

**Vintage rule:** do not overwrite earlier quarterly snapshots when WGC revises historical series. Store every ingestion with a new snapshot ID and use the latest snapshot for current analysis; historical backtests must select the snapshot that was available at the historical decision time.

**Jewellery definition:** the canonical `jewellery_demand_tonnes` metric maps to WGC `Jewellery fabrication`, the sector's Gold Demand Trends demand measure. `jewellery_consumption_tonnes` is stored separately as an end-use consumption measure; the two are not interchangeable because inventory changes sit between them. The same rule applies to other overlapping aggregate/component series: do not add them together without a documented accounting identity.

**WGC methodology caveats:** quarterly central-bank demand is an aggregate of reported changes plus an estimate of unreported official-sector activity; it is not the same measure as WGC monthly reported-only statistics. WGC states all historical values are revisable. Its Q1 2010–Q4 2013 series is a synthesized historical series, while Q1 2014 onward is provided by Metals Focus. The ingestion records the method/coverage label per observation; do not treat estimated central-bank demand as a directly observed transaction flow.

**Horizon:** structural/slow context, not M5/M15 execution. The ingestion records quarter-end `as_of`, page publication date, API response time and retrieval time separately. The validator requires period alignment before reporting `AVAILABLE`; mismatched periods become `PARTIAL`. Do not net demand and supply when periods, coverage or definitions do not match.

### 3.3 Futures positioning — CFTC

CFTC COT is tracked separately from physical demand/supply. It is weekly positioning context, not signed intraday order flow and not an explanation of a participant's intent.

Use report date, category, net position, change, historical percentile/z-score and lookback coverage. Preserve the CFTC reporting lag. Never infer that Managed Money or Dealers are necessarily expressing a simple bullish/bearish opinion.

### 3.4 Market microstructure — actual trades, quotes and depth

**Question:** Is price movement accompanied by aggressive trade flow, displayed liquidity changes or a change in market impact?

Required evidence for genuine order-flow analysis:

- Timestamped trade prints with quantity and explicit aggressor side, or sufficiently synchronized bid/ask quotes to classify the trade.
- Best bid/ask prices and displayed sizes; deeper levels when the source provides them.
- Source/provider, instrument, contract, timestamps, units and session identity.
- For OFI, sequential quote/queue updates (adds, cancels, executions and price changes); a single book snapshot is not OFI.

The current `src/order_flow.py` classifies only explicit `aggressor_side` or a quote test using supplied bid/ask. A generic `side` field is not accepted because its semantics may be ambiguous. A book is valid only when both best prices and both sizes are present.

The multi-domain adapter now requires provider provenance and an observation timestamp no older than five minutes before using order-flow evidence. A stale or unattributed packet cannot vote.

**Important current gap:** the production main pipeline does not supply timestamped CME/COMEX trade and order-book records. The correct production result is `UNKNOWN`. `market_flow_engine.py` describes price-path / structural nodes and must not be renamed Order Flow. OHLC rejection, wick or volume proxies are not OFI, absorption or queue imbalance.

**Next data decision:** verify entitlement and actual feed schema before implementing an ingestion adapter. CME depth products may require a licensed API, WebSocket or DataMine entitlement. Do not claim a live feed exists merely because an extraction module exists in the repository.

### 3.5 Options intelligence — volatility and hedging mechanics

Keep the established options engines and their source fields, but enforce these semantics:

- Delta: option price sensitivity / directional-equivalent exposure, under the model convention.
- Gamma: rate of change of delta; regime and concentration can affect hedge feedback.
- Vega: sensitivity to implied volatility.
- Theta: time decay, conditional on the pricing model and inputs.
- IV: implied future volatility under the pricing convention, not realized volatility.
- Skew / risk reversal: relative IV premium by moneyness and option side; do not calculate 25-delta skew from a shared per-strike IV if distinct call/put observations are absent.
- Term structure: compare comparable expiries and DTE.
- Call/Put Wall, Gamma Flip, Max Pain and Net GEX: deterministic estimates based on observed chain coverage, with formula, units and assumptions retained.

OI is unsigned outstanding contracts. OI and change in OI do not reveal trade initiation, the dealer's side, or whether a position is opening/closing long/short. Dealer gamma sign must remain a model scenario unless participant inventory is observed.

### 3.6 Behavioral psychology — observable proxies, not mind-reading

**Question:** Is the observable market behavior consistent with crowding, attention, anchoring, loss aversion or reflexive feedback?

Potential measurable proxies:

| Behavioral concept | Observable proxy | Invalid inference to avoid |
|---|---|---|
| Herding / crowding | Position concentration, co-movement, unusually one-sided flow, crowded COT percentile | "Everyone is long" from price alone |
| Attention / FOMO | Abnormal volume, extreme return, timestamped news/attention burst | "Retail is chasing" without participant data |
| Anchoring | Repeated response around prior close, VWAP, round number or prior session level | Claiming traders' mental reference price |
| Loss-aversion / forced exit | Failed reclaim, clustered stop/sweep response, fast unwind after a level breaks | Claiming the exact stop population |
| Squeeze / reflexivity | Price acceptance beyond a level plus confirming flow/volatility and subsequent follow-through | Calling any fast rally a short squeeze |
| Absorption candidate | Classified aggressive flow with limited displacement and repeated replenishment/quote evidence | Calling a wick or stalled candle proven absorption |

The existing `src/market_psychology.py` already creates price-journey, wall-interaction, positioning and squeeze hypotheses. Keep those hypotheses visible with evidence and invalidation, but do not turn them into an independent directional vote. Psychology features must pass event studies and ablation before they affect ranking.

## 4. Evidence fusion and decision logic

The current evidence fusion is intentionally conservative:

- Confirmed structural bias: primary intraday directional evidence.
- Fresh, aligned Macro regime: low-weight swing/context evidence only.
- Classified aggressor flow: intraday evidence only when the microstructure packet is available and fresh.
- M15 price journey: corroboration if structure is already present; do not count it as an independent second vote.
- Physical supply/demand and COT: context, not intraday votes.
- OI/GEX: positioning and hedging context, no automatic directional vote.
- Psychology: mechanism hypotheses and counter-evidence, not a hidden-intent vote.

Existing weights are heuristic evidence-ranking weights, not probabilities, posterior likelihoods or win-rate estimates. They must be validated through ablation tests and walk-forward evaluation.

### Scenario sequence

1. Detect market regime and data quality.
2. Build a higher-timeframe thesis from confirmed structure and slow macro context.
3. Map options levels, volatility conditions and expiry-specific concentrations.
4. Inspect behavioral hypotheses and counter-evidence.
5. Require real microstructure data before making order-flow claims.
6. Construct Base / Alternative / Invalidation scenarios with explicit observable conditions.
7. Let the deterministic execution and risk engines decide whether an entry is valid.
8. If trigger, invalidation, stop, target or risk constraints are missing, emit no executable trade plan.

A directional thesis is not an entry. A strong macro backdrop cannot override a poor intraday execution location.

## 5. Delivery contract

Keep the existing minimalist Telegram and Discord presentation. The multi-domain output is a reasoning/evidence packet, not a request to dump every field to the user.

The customer-facing note should still read as one connected explanation:

`NOW → CHANGE → WHY → CONFLICT → EXPECTATION → TRIGGER / INVALIDATION → TRADE PLAN`

Only include an intelligence concept when it changes the current explanation or execution decision. Omit unavailable metrics rather than printing empty labels.

## 6. Validation plan

Before any feature becomes a directional vote:

1. Validate source entitlement, schema, timestamps, instrument and units.
2. Persist point-in-time observations and publication/revision timestamps.
3. Define the feature deterministically and test missing/stale/malformed inputs.
4. Compare against a price-only baseline.
5. Add one feature family at a time and run ablation tests.
6. Use chronological walk-forward evaluation; remove overlapping labels and leakage, not just random train/test splits.
7. Include spread, slippage, latency, partial/missed fills and rollover costs.
8. Evaluate by session, event window, volatility regime and market regime.
9. Measure expectancy in R after costs, drawdown/tail loss, MAE/MFE, false-trigger and abstention rates.
10. Shadow the feature before promotion; green CI demonstrates software correctness, not a trading edge.

## 7. Current implementation status

| Area | Merged into `main` | Still missing |
|---|---|---|
| Macro | Freshness, coverage, date-alignment and multi-horizon regime gates; correct macro label mapping | Vintage-safe historical data and calibrated thresholds |
| Macro event transmission | Existing event engine surfaced into multi-domain context | Full point-in-time cross-asset event study across many events |
| Gold physical economics | Validated source/date/unit/freshness contract; immutable WGC snapshot ingestion and latest-quarter loader merged; COT explicitly separated | Target-database activation, secure ETF holdings/flows, point-in-time historical macro data |
| Market structure | Explicitly named OHLC-derived structure | No new source feed required |
| Market microstructure | Explicit aggressor/quote classification, valid book requirement, timestamp/provenance gate | Licensed live CME trade/book feed and persistent history |
| Psychology | Existing observable hypothesis layer retained; no emotional/participant-intent claims | Empirical calibration and ablation of each behavioral feature |
| Options | Existing Greeks/GEX/IV/expiry engines retained | Continue independent model-arbitrage and dealer-sign validation |

## 8. Research references

- Cont, Kukanov & Stoikov (2011), *The Price Impact of Order Book Events* — NYSE Level-I evidence; OFI and market depth. https://arxiv.org/abs/1011.6402
- Takahashi (2025 preprint), *Returns and Order Flow Imbalances: Intraday Dynamics and Macroeconomic News Effects* — E-mini S&P 500; news changes the price/flow relationship. https://arxiv.org/abs/2508.06788
- World Gold Council, *Historical demand and supply* — quarterly/annual demand by sector and supply by mine production, recycling and producer hedging. https://www.gold.org/goldhub/data/gold-demand-by-country
- World Gold Council, *Gold Demand Trends*. https://www.gold.org/goldhub/research/gold-demand-trends
- CFTC, *Commitments of Traders*. https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm
- CME Group, *Futures and Options Data*. https://www.cmegroup.com/market-data/browse-data/catalog/futures-and-options-data.html
- Baker & Wurgler (2006), *Investor Sentiment and the Cross-Section of Stock Returns*. https://onlinelibrary.wiley.com/doi/10.1111/j.1540-6261.2006.00885.x
- Barber & Odean (2008), *All That Glitters: The Effect of Attention and News on the Buying Behavior of Individual and Institutional Investors*. https://academic.oup.com/rfs/article-abstract/21/2/785/1607197
- Bikhchandani, Hirshleifer & Welch (1992), *A Theory of Fads, Fashion, Custom, and Cultural Change as Informational Cascades*. https://www.journals.uchicago.edu/doi/10.1086/261849
- FRED series: DGS2, DGS10, DFII10, T10YIE, DFF and DTWEXBGS. https://fred.stlouisfed.org/

**Transferability warning:** the cited OFI evidence includes equities and equity-index futures. It supports the data and mechanism design, not an untested claim that the same coefficients or predictive effect hold for COMEX Gold or XAUUSD.
