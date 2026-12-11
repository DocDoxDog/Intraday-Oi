# Intraday-Oi Research Review — 2026-12-11

## Purpose and scope
Evidence-led review of the XAUUSD / COMEX Gold options intelligence stack: OI and GEX, gold futures/spot basis, CFTC positioning, macro transmission, microstructure, intraday volatility, behavioral proxies, SMC/auction structure, data engineering, execution and validation. This is a research/engineering review, not a claim that a trading edge exists.

## Core conclusions
1. **OI is unsigned inventory, not order flow.** Each open contract has a long and a short. Price + ΔOI cannot identify buyer/seller initiation, new longs, short covering or dealer inventory.
2. **GEX is assumption-dependent.** The current call-positive / put-negative convention is a model scenario, not observed dealer positioning. Keep sign convention, formula version, multiplier, units, DTE, IV source and coverage attached to every result.
3. **Spot/futures basis is dynamic.** Preserve synchronized spot, futures, basis and CFD values. A smoothed basis is not a fresh quote. Contract maturity, EFP and roll effects matter.
4. **Gold has intraday seasonality.** Precious-metals high-frequency research finds time-of-day patterns in returns, volatility, volume and spread. Normalize volatility/range by session and time bucket, then validate on current data.
5. **Volume is not OI.** A gold futures study finds volume positively related to volatility; OI's effect is less stable and maturity-dependent. Never substitute OI for traded volume.
6. **Order-flow impact depends on liquidity.** OFI and market depth explain short-horizon price impact in limit-order-book research. News and liquidity stress alter the relationship. OHLCV is not OFI; candle direction is not aggressor classification.
7. **Macro is a transmission chain.** Release surprise → expected Fed path → real/nominal yields and USD → gold reaction. Central-bank purchases, ETF flows, physical demand and geopolitical risk are slower context. Observe price/yield/USD response; don't assume a one-variable rule.
8. **Psychology must be observable.** Failed breaks, acceptance/rejection, sweeps/reclaims, compression/expansion and follow-through are valid observable proxies. Never infer the identity or intent of a dealer, institution or retail trader from OI/candles.
9. **Correlated evidence must not inflate confidence.** Structural bias and M15 price journey are related observations; count as one evidence family, not two independent votes.
10. **A candle is final only after its close boundary.** Timestamp <= now is insufficient for a bar timestamped at its open.

## Domain guidance

### Options / OI / Greeks
- Keep raw chains and all strike-level OI-derived records in Supabase only.
- Separate source facts (OI, source OI change, volume, IV, Greeks) from derived estimates (GEX, DEX, Vanna, Charm, walls, gamma flip) and assumptions (dealer sign).
- ΔOI expansion/contraction is a positioning change only. Require signed option trades/quotes or participant data for directional flow attribution.
- Do not merge expiries without explicit normalization; preserve contract/expiry and DTE.
- GEX completeness requires known OI/Greeks across the relevant strike set. Report partial coverage and missing rows.

### Gold spot / futures / basis
- Store synchronized spot mid, GC futures price, basis = futures − spot, contract month, DTE, source timestamps and converted CFD price.
- Track basis in dollars and bps, z-score/percentile, change and mean-reversion behavior by session and maturity.
- Contract rolls must not create artificial technical gaps. Maintain active and next contract identity.
- If source timestamps are too far apart, mark the conversion stale rather than silently using a stabilized basis.

### CFTC COT
- CFTC COT is Tuesday positions and generally released Friday.
- Disaggregated categories: Producer/Merchant/Processor/User, Swap Dealers, Managed Money, Other Reportables.
- CFTC states classification is based on predominant business purpose; it does not know the specific reason for each trader's positions.
- COT is weekly context, not intraday flow. Percentile/z-score labels must disclose history length; don't call a short history “52-week”.

### Macro / economics
- Separate actual/forecast/previous/revisions, units and event-specific surprise.
- Separate economic interpretation, policy repricing, yields/USD response, gold response and reversal risk by horizon (T+0/T+5/T+15/T+30/T+60).
- Strong payrolls, inflation and growth can have different sign semantics; FOMC guidance cannot be reduced to the numeric rate alone.
- Track central-bank reserve demand and ETF flows as slow drivers, with publication timestamps and source provenance.

### Microstructure
- Required for genuine OFI: classified trade prints, bid/ask quotes, multi-level depth, adds/cancels, replenishment/depletion, spread, trade size and impact.
- Don't substitute candle direction for aggressor flow, OI for volume, spread for depth, or rejection for proven absorption.
- If these feeds are unavailable, output UNKNOWN or clearly labelled price-action proxies.

### Volatility / regimes
- Compare IV and realized volatility on matched horizons and consistent annualization.
- Normalize ATR, realized volatility and range by time-of-day/session.
- Separate ordinary realized volatility, jumps/event shocks and post-event digestion.
- Candidate regimes: BALANCE, TREND, COMPRESSION, EXPANSION, EVENT_SHOCK, POST_EVENT_DIGESTION. Definitions must be observable and tested.

### Psychology / SMC / auction
- Keep BOS/CHoCH/OB/FVG/sweeps/equal highs-lows as operational hypotheses, not universal laws.
- Require completed candles, confirmed pivots, hierarchy (external/intermediate/internal), session filters, historical OB invalidation, FVG mitigation, bounded liquidity clusters and deterministic outside-bar handling.
- Do not claim absorption or volume confirmation without actual traded volume/order-book evidence.

### Backtesting / ML / execution
- Hypothesis first; compare against a price-only baseline; add one feature family at a time.
- Use point-in-time datasets, chronological splits, purging/embargo for overlapping labels, walk-forward and regime-stratified tests.
- Include spread, slippage, latency, partial/missed fills and roll costs.
- Track expectancy in R after costs, PF, drawdown/tail loss, MAE/MFE, time-to-target, false-trigger/abstention rates and regime/session breakdown.
- Use PBO/Deflated Sharpe or other multiple-testing controls where appropriate. Never promote an in-sample winner directly to production; shadow first.

## Implemented in this branch
- Replaced unsupported OI-derived labels NEW_LONG / SHORT_COVER / LONG_LIQUIDATION with observed OI/price co-movement patterns, confidence fixed at zero, and explicit non-attribution limitations.
- Prevented M15 price journey from becoming a second independent vote when structural bias is already available.
- Added actual interval metadata to OI history deltas; retained legacy history_delta_1h key as a compatibility alias and documented actual interval.
- OHLCV finality now requires timestamp + timeframe duration <= as_of, even when source omits is_final or marks it true early.

## Next research/engineering priorities
P0: Run merged main live in no-notify mode; verify source freshness, quote/basis integrity, Supabase persistence, CFTC fetch and all report payloads.
P1: Audit SMC session filters, swing hierarchy, OB invalidation and FVG mitigation; add deterministic tests.
P1: Add session-normalized realized volatility and event-conditioned range baselines.
P1: Validate COT 52-week sample completeness and add report publication timestamp.
P2: Build contract-roll-aware basis/EFP history and mean-reversion diagnostics.
P2: Integrate signed trade/quote OFI only if licensed feed and historical coverage are available.
P2: Integrate WGC ETF/central-bank data as dated slow context.
P2: Add purged walk-forward research harness with costs and multiple-testing controls.

## Sources

### Primary sources
- CFTC COT overview / Tuesday data and Friday release: https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm
- CFTC Disaggregated categories and definitions: https://www.cftc.gov/MarketReports/CommitmentsofTraders/DisaggregatedExplanatoryNotes/index.htm
- CFTC Disaggregated Combined dataset: https://publicreporting.cftc.gov/Commitments-of-Traders/Disaggregated-Combined/kh3c-gbw2
- CME Gold Futures specifications: https://www.cmegroup.com/markets/metals/precious/gold/specs
- CME Gold Options specifications: https://www.cmegroup.com/markets/metals/precious/gold/specs/options
- World Gold Council Goldhub data: https://www.gold.org/goldhub/data
- Chicago Fed, “What Drives Gold Prices?” (2021): https://www.chicagofed.org/publications/chicago-fed-letter/2021/464
- Federal Reserve, “Order Flow Imbalances and Amplification of Price Movements” (2025; Treasury market): https://www.federalreserve.gov/econres/notes/feds-notes/order-flow-imbalances-and-amplification-of-price-movements-evidence-from-u-s-treasury-markets-20251103.html

### Academic sources
- Matsui et al., “On the Dynamics of Solid, Liquid and Digital Gold Futures” (2022): https://arxiv.org/abs/2202.09845
- “Market Making in Spot Precious Metals” (2024): https://arxiv.org/abs/2404.15478
- “Stylized facts of intraday precious metals” (2017): https://pmc.ncbi.nlm.nih.gov/articles/PMC5407636/
- “Returns and Order Flow Imbalances: Intraday Dynamics and Macroeconomic News Effects” (2025; S&P E-mini): https://arxiv.org/abs/2508.06788
- Cont, Kukanov & Stoikov, “The Price Impact of Order Book Events” (2010): https://arxiv.org/abs/1011.6402
- “Inferring Latent Market Forces…” (2025 preprint; SPY, not gold): https://arxiv.org/abs/2512.17923
- “Two centuries of trend following” (2014): https://arxiv.org/abs/1404.3274
- “Exploiting the dynamics of commodity futures curves” (2023): https://arxiv.org/abs/2308.00383
