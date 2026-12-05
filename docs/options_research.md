# Options Research Program

## Research objective

Improve the GOLD OI BOT's options layer without turning options positioning into a false directional oracle. The research target is better ranking of future market states after costs, not the highest in-sample backtest.

## External projects reviewed

- python-options-pricing — Black/Monte Carlo pricing, first-order Greeks, implied-volatility inversion, SVI smiles, arbitrage checks, and hedging validation. Its README reports validation against QuantLib and a real AAPL chain. License: MIT. Reference: https://github.com/matthieu-briche/python-options-pricing
- py_vollib — fast Black/Black-Scholes/Black-Scholes-Merton pricing, implied volatility and Greeks using LetsBeRational. Reference: https://github.com/vollib/py_vollib
- gex_data — a compact, MIT-licensed example of price-dependent GEX profiles and gamma-flip detection from option OI/IV. Reference: https://github.com/GMestreM/gex_data
- options-flow — research methodology emphasizing chronological replay, feature ablations, probability ranking, prevalence/PR-AUC, stability across seeds, and higher-order option exposures such as gamma, delta, charm, vanna, vomma, speed, color, and zomma. Reference: https://github.com/fridary/options-flow
- volatility-surface — SVI/SSVI/eSSVI parameterizations and butterfly/calendar diagnostics. Reference: https://github.com/Arhayout/volatility-surface
- gammagrid — broad reference for GEX, DEX, vanna/charm, max pain, OI replay, IV surface and unusual-activity features. It is AGPL-3.0, so this project uses it as a feature-design reference rather than copying code. Reference: https://github.com/gammagrid/gammagrid

## What we are adding

### 1. Pricing / IV validation
`src/options_surface_lab.py`

- Black-76 price and Greeks
- robust bisection implied-volatility solver
- per-expiry raw SVI calibration
- Lee wing-slope sanity checks
- price-dependent GEX profile and gamma flip
- deterministic Greek summaries

### 2. Model comparison
`src/options_model_benchmark.py`

The benchmark compares:

1. PRICE_ONLY
2. GEX_CONDITIONED
3. WALLS
4. VOLATILITY
5. OI_FLOW
6. OPTIONS_CORE
7. OPTIONS_FULL

Every candidate is evaluated chronologically out-of-sample with multiple seeds. The benchmark reports AUC, Brier score, accuracy, and top-vs-bottom decile future-return spread.

### 3. Point-in-time replay dataset
`scripts/run_options_model_research.py`

Snapshots are labeled only with bars strictly after snapshot time. This avoids using future market information in the feature row.

## Optimization policy

We will not select the model from one backtest number.

The promotion ladder is:

`baseline -> chronological OOS -> walk-forward -> purged/embargo replay -> parameter stability -> feature ablation -> unseen OOS -> shadow`

TPE/Optuna remains the primary optimizer challenger, with Random Search and Differential Evolution as baselines. The production bot is not modified by the research runner.

## Current database evidence

The Supabase project currently contains:

- 1,661 GOLD options snapshots, from 2026-07-21 through 2026-11-18.
- 9,020 M5 XAU/USD bars in the same general research window.
- 1,211 H1 bars, 3,914 M15 bars and 26,117 M1 bars.
- `trade_plan_journal` currently has no closed R-multiple history.

The options snapshot history is therefore suitable for point-in-time options feature research, but trade-plan optimization still needs more actual trade outcomes.

## Important interpretation rule

GEX, DEX and higher-order dealer exposures are modeled exposures under a sign assumption, not observed dealer books. A model wins only if the resulting features improve out-of-sample ranking/returns, not because the label sounds institutional.