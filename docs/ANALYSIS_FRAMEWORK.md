# Gold market analysis framework

## Objective
Produce a conditional expectation for XAUUSD/GC, not a trade signal or a guessed market-maker narrative. The framework separates measured observations, derived metrics, and hypotheses.

## Evidence hierarchy

1. **Price discovery / execution (intraday authority):** completed M5/M15 bars, H1/H4 structure, spread, volume, session, volatility and last-mile quote age. Price acceptance/rejection confirms whether a level is actually being respected.
2. **Options positioning (structural context):** strike-level call/put OI, OI change, IV surface, delta/gamma/vanna/charm estimates, expected ranges and expiry concentration. OI change alone is not signed flow. A call/put wall is a concentration, not guaranteed support/resistance. GEX dealer-flow interpretation depends on sign conventions and assumptions about dealer positioning.
3. **Large participants (slow context):** CFTC Disaggregated COT for COMEX Gold managed money, swap dealers, producers/merchants and other reportables. The position date is Tuesday and the report is normally published Friday, so it is not intraday flow. Use net position, weekly change, percentile/z-score and concentration as positioning context.
4. **Macro transmission:** real Treasury yields, nominal yields, broad USD, Fed policy expectations, inflation, labor, growth, liquidity and geopolitical risk. Treat real yield/USD as explanatory channels, not deterministic one-variable rules. Confirm the actual gold response.
5. **Microeconomics / microstructure:** classified aggressor volume, order-flow imbalance, bid/ask depth, spread, replenishment/cancel activity, volume profile and price impact. OHLCV cannot substitute for order-book or aggressor-side data. Label proxies explicitly.
6. **Market psychology (observable proxies only):** failed breaks, acceptance/rejection, range expansion, volatility compression, liquidity sweeps and follow-through. Never claim to know the identity or intention of retail traders, dealers or institutions from candles/OI alone.
7. **Behavioral regime:** distinguish trend/continuation, balance/mean reversion, squeeze/volatility expansion, event shock and post-event digestion. Use competing scenarios with invalidation rather than a single deterministic narrative.

## Fusion rules
- OI/GEX/walls do not cast bullish/bearish votes.
- Use structure and observed price path for intraday direction; use macro and COT as slower context.
- Use aggressor-flow direction only when the source explicitly provides classified trades.
- Show domain conflicts instead of averaging them away.
- Confidence labels describe evidence alignment, never calibrated probabilities.
- Unknown, stale, incomplete or delayed sources must remain UNKNOWN; never forward-fill them into a fresh signal.
- Any high-impact event within 90 minutes raises event risk and requires wider uncertainty / execution caution.

## Data storage
- Raw options chain, strike rows, OI snapshots and OI-derived FE/GEX archives: Supabase only.
- Public GitHub: source code, tests, docs, non-OI technical/macro/news evidence and non-sensitive aggregated trade outcomes.
- Do not commit OI-derived narratives, gamma levels, strike-level data or raw option payloads to GitHub.

## Research anchors
- Full cross-domain research review and implementation priorities: [RESEARCH_REVIEW_2026-12-11.md](RESEARCH_REVIEW_2026-12-11.md).
- OI + price co-movement is an observed pattern only; it must not be labelled NEW_LONG, SHORT_COVER or LONG_LIQUIDATION without signed trade/participant evidence.
- Structural bias and M15 price journey are correlated evidence; the journey is corroboration, not a second independent vote.
- A bar is final only when its interval close boundary has passed (bar open timestamp + timeframe duration <= as_of), even if the provider omits or prematurely sets an is_final flag.
- CFTC Disaggregated Combined Gold positioning is fetched from the public CFTC API, cached under `.runtime/` (never committed), and treated as slow context. The source reports Tuesday positions and normally publishes Friday.\n- CFTC COT definitions and reporting lag: https://publicreporting.cftc.gov/resource/kh3c-gbw2.json (Disaggregated Futures and Options Combined API)\n- CFTC explanatory notes: https://www.cftc.gov/MarketReports/CommitmentsofTraders/ExplanatoryNotes/index.htm
- CFTC COT release schedule: https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm
- World Gold Council data and research: https://www.gold.org/goldhub/data
- Disclosed COMEX gold GEX methodology (working paper; treat as a methodology reference, not a validated trading edge): https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7098358
- Federal Reserve research on order-flow imbalance and liquidity amplification: https://www.federalreserve.gov/econres/notes/feds-notes/order-flow-imbalances-and-amplification-of-price-movements-20251103.html


## Daily Return × Daily Range × OI × 3σ research

- Methodology and implementation specification: [Daily Return vs Daily Range × OI × 3σ](research/daily_return_daily_range_oi_3sd.md).
- Keep signed session return, unsigned range/true range, futures OI, options OI and OI-weighted strike dispersion as distinct measurements.
- Daily 3σ return, daily 3σ range, OI-change 3σ, OI-weighted Strike 3SD and IV-implied expected move must have separate names and data contracts.
- CME GC and XAU/USD CFD use separate DST-aware session/trade-date calendars; never assign daily bars by UTC midnight.
- OI features require the effective OI trade date and stable contract keys. Snapshot retrieval time is not the OI as-of date.
- OI/return quadrants are participation context only; they do not identify participant direction or aggressor flow.
