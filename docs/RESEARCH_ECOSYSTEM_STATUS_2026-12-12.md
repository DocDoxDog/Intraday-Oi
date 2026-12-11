# Intraday-Oi Research Ecosystem Status — 2026-12-12

## Purpose

Map the eight research pillars to the code that already exists in Intraday-Oi. This is an implementation and evidence audit, not a claim that any feature has a profitable trading edge.

## Eight-pillar coverage

| Pillar | Existing implementation | Current maturity | Unclosed evidence gap |
|---|---|---|---|
| 1. Research, backtesting and ML | `src/optimization_lab.py`, `src/options_model_benchmark.py`, `src/options_model_league.py`, `src/optimization_benchmark.py` | Research-only chronological evaluation, price-only controls, feature ablation and parameter stability tools | The row-gap embargo is not label-aware purging. Add label end-times, overlap removal, nested selection discipline and execution costs before claiming unbiased OOS performance. |
| 2. Options OI, volatility and hedging | `src/oi_intelligence.py`, `src/gex.py`, `src/iv_analytics.py`, `src/options_surface_lab.py`, `src/options_data_quality.py` | Deterministic OI/IV/GEX context and descriptive quality gates | GEX remains assumption-dependent; raw OI does not reveal dealer sign or aggressor direction. SVI/calendar/butterfly validation and model convergence require separate proof. |
| 3. Macro and microeconomic intelligence | `src/macro_event_engine.py`, `src/macro_causality.py`, `src/cftc_cot.py`, `src/event_outcome_engine.py` | Actual/forecast/previous normalization, indicator-specific transmission hypotheses, COT context and post-event outcome measurement | Preserve release revisions and point-in-time data vintages. Build consistent T+0/T+5/T+15/T+30/T+60 cross-asset event studies. |
| 4. News and financial AI | `intelligence/news/`, `src/news_event.py`, `src/news_daily_brief.py`, `src/telegram_delivery.py` | Source-aware ingestion, deduplication, ranking, reconciliation and delivery paths | Measure source coverage, freshness, duplicate rate, factual extraction accuracy and realized market response. LLM prose must not become a source of financial facts. |
| 5. Microstructure and order flow | `src/order_flow.py`, `src/market_flow_engine.py`, `src/liquidity_engine.py` | Conditional feature extraction when classified trades or book observations are supplied; price-path structure is separately represented | Repository presence is not proof of an entitled live feed. Verify timestamped prints, quote/depth coverage, aggressor classification and session continuity before reporting OFI, absorption or book imbalance as observed. |
| 6. SMC, auction and technical structure | `src/smc_structure_engine.py`, `src/technical_analysis.py`, `src/market_flow_engine.py` | Deterministic structure and close-confirmed path/event hypotheses | Validate pivot confirmation, session dependence, invalidation/mitigation and post-event outcomes. These labels are testable hypotheses, not universal market laws. |
| 7. Data engineering, provenance and time series | `intelligence/news/source_registry.py`, `intelligence/news/provenance.py`, `intelligence/news/event_clock.py`, `src/data_clock.py`, `src/ohlcv_store.py`, `src/time_series_engine.py` | Explicit source/time/provenance and completed-bar safeguards across several pipelines | Enforce common event-time, published-time, retrieved-time and as-of contracts across every source. Keep stale, shifted, missing and revised values distinguishable. |
| 8. Delivery, reliability and observability | `src/telegram_delivery.py`, `src/telegram.py`, `tests/test_main_delivery_resilience.py`, `.github/workflows/ci.yml` | Retry/fallback and delivery regression coverage; current main CI jobs passed on 2026-12-12 audit | The repository-wide Code Quality Audit job is advisory: it has `continue-on-error: true` and its lint/type/security commands use `|| true`. A green job does not prove those checks passed. |

## Audit findings corrected in this change

1. The Options data-quality report previously marked `expected_range` ready unconditionally. It now requires a positive underlying, DTE and IV. These inputs are passed from the deterministic quant-metrics layer; OI is not required for an IV-derived range.
2. The generic GEX readiness gate previously allowed IV coverage to substitute for observed per-strike gamma. It now requires paired call/put OI and gamma observations on enough rows. The research-only `gex_price_profile()` is intentionally separate: it requires paired OI plus IV and positive forward/DTE, then derives Black-76 gamma with an explicit `MODEL_ASSUMPTION` label.
3. Delta-exposure readiness now counts rows that contain paired call/put OI and both deltas together, rather than separately counting potentially disjoint call/put delta rows.
4. The research feature builder previously substituted RSI=50 when RSI was missing, and DTE=1 day when expiry metadata was missing. Missing RSI is now omitted and missing/non-positive DTE cannot create expiry-scaled features.
5. Zero-valued fields are preserved as observations rather than treated as absent during feature input fallback.
6. The Options research lab accepts IV consistently as either decimal (0.25) or percent (25.0) and normalizes it before Black-76/SVI calculations.
7. The live IV/RV utility and the research model league now share a Gold M15 annualization convention of 252 sessions × 23 hours × 4 bars/hour (23,184 periods/year). This is an explicit approximation, not a substitute for a venue/feed-specific holiday and session calendar.

## Prioritized R&D backlog

### P0 — Evidence correctness
- Keep unknown, stale and incomplete market inputs out of quantitative features.
- Keep observed source values, deterministic derivations and scenario assumptions separately labelled.
- Retain point-in-time and contract/expiry provenance for options and macro data.

### P1 — Research validity
- Extend walk-forward splitting with event/label end-times so purging can remove overlapping labels; do not rename a fixed row gap as purged CV.
- Add session-normalized realized-volatility and event-conditioned range baselines.
- Build fixed-horizon, cost-aware event studies for macro releases, structural transitions and options-state changes.
- Compare every candidate feature family against price-only and simpler benchmarks.

### P1 — Microstructure entitlement gate
- Confirm a licensed source provides timestamped trade prints, bid/ask quotes and depth.
- Until verified, report order-flow availability as UNKNOWN and do not promote candle-derived proxies to OFI or true absorption.

### P2 — Options model research
- Validate SVI/SSVI calibration, calendar and butterfly arbitrage diagnostics, fit residuals and expiry mapping.
- Test American futures-option exercise/assignment and tree convergence independently before production use.
- Treat dealer gamma sign as a scenario, never as an observed fact from OI alone.

## Promotion rule

A feature moves from research to shadow mode only after: source/entitlement validation → point-in-time dataset → deterministic definition → regression/property tests → price-only baseline → chronological out-of-sample evaluation → transaction-cost sensitivity → regime/session stability → shadow monitoring. A successful CI run proves software checks, not a trading edge.
