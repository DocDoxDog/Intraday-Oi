# Options Research Program

## Research objective
We are testing options as an information layer, not treating OI/GEX as a directional oracle. Promotion requires chronological OOS evidence and stability.

## Hypotheses sourced from the attached MTraders knowledge base
- OI + Intraday + IV should be tested as separate information layers rather than a single score.
- Vol2Vol compares volume activity across strike/expiry/time and should be tested only when source volume exists.
- GEX, Gamma Flip, Vanna, Charm, Call/Put Wall and OI-vs-Volume/Bid-Ask relationships are model hypotheses, not observed dealer inventory.
- IV/RV, smile/skew and expected-move features should be evaluated against price-only controls.
- Futures/CFD basis/drift must be locked point-in-time when mapping option strikes to CFD.

## External projects reviewed
- python-options-pricing: pricing/Greeks, SVI, no-arbitrage checks, market-data validation and hedging backtests. MIT. https://github.com/matthieu-briche/python-options-pricing
- py_vollib: Black/BSM pricing, Greeks and implied volatility reference implementation. https://github.com/vollib/py_vollib
- volatility-surface: SVI/SSVI/eSSVI and butterfly/calendar diagnostics. https://github.com/Arhayout/volatility-surface
- gammagrid: GEX/DEX/Vanna/Charm, IV surface, OI replay, unusual activity and exposure heatmaps. AGPL-3.0; use as design reference only. https://github.com/gammagrid/gammagrid
- options-flow: chronological replay, higher-order exposure features, probability ranking and stability-oriented research workflow. https://github.com/fridary/options-flow
- EzOptions-Schwab: historical exposure surface and higher-order exposure dashboards. https://github.com/EazyDuz1t/EzOptions-Schwab

## Current enhanced league

`PRICE_LOGISTIC` / `PRICE_EXTRA_TREES` are controls.

`OI_IV_LOGISTIC` tests the MTraders-style OI + intraday + IV combination.

`OPTIONS_CORE_EXTRA_TREES` adds Gamma, wall geometry and OI flow.

`OPTIONS_EXPOSURE_HGB` adds DEX and higher-order proxies.

`OPTIONS_FULL_HGB` adds basis/drift.

Each candidate is evaluated on chronological OOS folds using multiple seeds. Metrics include AUC, Brier, log loss, top-vs-bottom decile future-return spread and a bounded composite score.

## Improvement loop
1. Build a point-in-time dataset.
2. Run price-only controls.
3. Add one feature family at a time.
4. Compare linear vs nonlinear learners.
5. Tune only inside the training/validation boundary with TPE.
6. Re-run later OOS folds untouched.
7. Reject models with unstable seed/fold performance.
8. Run parameter perturbation / ablation before shadow deployment.

## Guardrails
- No production parameter is changed by the research runner.
- Dealer GEX/DEX/Vanna/Charm remain explicitly modeled exposures.
- No OI-change statement is interpreted as aggressor direction without independent flow evidence.
- Vol2Vol is skipped when source volume is unavailable.
- Supabase restriction can block the real-data replay without invalidating the code smoke tests.

## Daily Return × Range × OI research hypothesis

See [Daily Return vs Daily Range × OI × 3σ](research/daily_return_daily_range_oi_3sd.md).

Test as a separate feature family, not as a directional rule:
- signed daily close-to-close return, open-to-close return and session gap;
- normalized High-Low Range and True Range, CLV and range efficiency;
- CME GC delivery-month daily volume/OI and matched options OI changes by root/expiry/strike/right;
- lagged OI levels/changes, robust OI-change z-scores and expiry/roll controls;
- Parkinson, Garman–Klass, Rogers–Satchell and Yang–Zhang range-based realized-volatility estimators;
- distinct DAILY_RETURN_3SD, DAILY_RANGE_3SD, OI_CHANGE_3SD, OI_WEIGHTED_STRIKE_3SD and IV_EXPECTED_MOVE outputs.

Research controls:
- price-only baseline;
- price + volume;
- price + futures OI;
- price + options OI;
- combined model.

All predictors must be point-in-time available before the forecast timestamp. Use chronological walk-forward/out-of-sample testing, ablations, robust statistics and transaction-cost-aware outcome evaluation. OI increase/decrease does not imply long/short initiation; no OI feature receives directional authority by itself. The live data audit on 2026-12-30 found D1 OHLC unavailable and options OI EOD-delayed without an explicit as-of trade date, so daily OI 3σ remains INSUFFICIENT_HISTORY / AS_OF_UNKNOWN.
