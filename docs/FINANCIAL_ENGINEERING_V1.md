# Financial Engineering Core v1

**Status:** research/analytics foundation. Not an execution model or a claim of predictive edge.

## Contract and exercise treatment

CME's published Gold futures and Gold options contract unit is 100 troy ounces; price is quoted in USD per troy ounce. Standard COMEX Gold options are options on Gold futures, and COMEX Rulebook Chapter 115 §115101.F explicitly specifies **American-style exercise**, available on any business day through expiration. Option contract months are mapped to the corresponding underlying Gold futures contract month in §115101.

Official references:
- [CME Gold Futures specifications](https://www.cmegroup.com/markets/metals/precious/gold/specs)
- [CME Gold Options specifications](https://www.cmegroup.com/markets/metals/precious/gold/specs/options)
- [COMEX Rulebook Chapter 115 — Gold Option](https://www.cmegroup.com/rulebook/COMEX/1a/115.pdf)

For futures options, inputs must use:
- (F): the correct underlying futures contract price, not a CFD/spot proxy;
- (K): strike, in the same USD/oz units as (F);
- (sigma): annualized implied volatility as a decimal (0.25 = 25%);
- (T): exact time to the option expiry, expressed in calendar days / 365 in this v1 core;
- (r): continuously compounded annual discount rate;
- multiplier: explicit contract unit (100 troy ounces for standard OG; micro contracts require their own multiplier and product specification).

The core therefore contains **two distinct model paths**:
1. `black76_price`, `black76_greeks` and `implied_vol_black76` provide a European Black-76 benchmark. These functions are useful for reference pricing and European-style contracts, but do not by themselves capture early exercise in standard OG options.
2. `american_futures_option_price`, `american_futures_option_greeks` and `implied_vol_american_futures` provide an exercise-aware CRR-style binomial baseline for American options on futures. It assumes a lognormal futures-martingale process, deterministic continuously compounded rates and a fixed tree; the one-step transition probability is selected to preserve the futures martingale. The Greeks are finite-difference sensitivities.

The American tree is the more appropriate research baseline for standard OG than a European-only Black-76 value, but it is **not yet a production-certified exchange pricer**. Validate tree convergence, expiry timestamps, exercise cut-offs, delivery/assignment rules, margin cash flows, rate inputs and alternate contract types before using the output operationally. The v1 time basis (calendar DTE / 365) is a simplified convention; production should use actual expiry timestamps and the product's trading calendar.

Prices and Greeks default to per underlying unit. Set `contract_multiplier=100` to scale to the standard Gold option contract. Never silently combine a micro contract, a CFD, or a different expiry with standard GC/OG units.

## Implemented primitives

`src/financial_engineering.py` is dependency-light and deterministic:
1. European Black-76 prices, first-order Greeks and bounded IV inversion.
2. American futures-option CRR tree, numerical Greeks and bounded IV inversion.
3. Historical VaR and Expected Shortfall from loss observations. Positive input values mean losses. ES averages the worst empirical tail fraction with fractional boundary weighting.
4. Realized volatility from log returns with explicit periods-per-year annualization.

No function infers dealer inventory, signed order flow or a directional trading edge. No live execution parameter is changed by these functions.

## Validation

The test suite covers:
- European and American call/put implied-volatility round trips;
- American early-exercise intrinsic-value and European lower-bound checks;
- put-call parity and contract multiplier scaling;
- Greek finiteness, signs and contract scaling;
- gamma and vega against finite-difference repricing;
- invalid domains and non-finite data;
- empirical VaR/ES tail convention;
- realized-volatility annualization and insufficient-history behavior.

Run:
```bash
PYTHONPATH=. python -m pytest -q tests/test_financial_engineering.py tests/test_options_surface_lab.py
```

## Research extension priorities

### 1. Volatility surface quality
The SVI research API is exposed through `src/options_surface_lab.py`, with the diagnostics implemented in `src/svi_arbitrage.py`:
- `svi_static_arbitrage_check`: raw-SVI total-variance positivity, Lee left/right wing slope limits, and the Gatheral–Jacquier butterfly (g(k)) condition over a declared finite log-forward-moneyness grid. The single-slice fitter applies this check and returns `surface_usable`.
- `svi_calendar_arbitrage_check`: non-decreasing total variance across expiry slices at common log-forward-moneyness grid points. This is a separate multi-expiry check because a single fitted slice cannot establish calendar consistency.
- Fit success and `surface_usable` are kept separate. A converged optimizer result is not automatically accepted as an arbitrage-consistent surface.

These are finite-grid diagnostics, not a global proof. Calendar checks require synchronized forwards and exact expiry definitions. Further validation should compare SVI, SSVI and Nelson-Siegel maturity factors out of sample, and should account for bid/ask uncertainty, stale quotes and missing wings.

Research anchors:
- Gatheral & Jacquier, [Arbitrage-free SVI volatility surfaces](https://arxiv.org/abs/1204.0646).
- Cohort et al., [Robust calibration and arbitrage-free interpolation of SSVI slices](https://arxiv.org/abs/1804.04924).
- Kearney, Shang & Sheenan, [Implied volatility surface predictability: commodity markets](https://arxiv.org/abs/1909.11009).
### 2. Futures curve / basis
Store synchronized spot, active and next GC futures, contract month, expiry, source timestamps, basis in USD/oz and bps, and roll state. Do not treat a smoothed or stale basis as a live quote. Separate calendar-spread movement from spot/futures basis.
- Rouwenhorst et al., [The Fundamentals of Commodity Futures Returns](https://www.nber.org/system/files/working_papers/w13249/w13249.pdf).
- Bianchi et al., [Exploiting the dynamics of commodity futures curves](https://arxiv.org/abs/2308.00383).
- Matsui et al., [On the Dynamics of Solid, Liquid and Digital Gold Futures](https://arxiv.org/abs/2202.09845).

### 3. Tail-risk and model validation
Promote new features only after point-in-time data, chronological OOS tests, transaction costs, parameter lock and reporting the number of experiments. The current row-gap embargo is not label-aware purging.
- Bailey et al., [The Probability of Backtest Overfitting](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf).
- Bailey & López de Prado, [The Deflated Sharpe Ratio](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2460551).
- Martins-Filho et al., [Nonparametric conditional VaR and ES using EVT](https://arxiv.org/abs/1612.08099).

A later research stage should add EVT/POT, conditional volatility (e.g. GARCH), stress scenarios, VaR/ES backtests, purged/embargoed event labels, PBO/DSR, and a full experiment ledger. These are not included in v1 because calibrated thresholds and adequate point-in-time histories are required.

## Promotion gate

No model is promoted from research to live inference solely because it fits the current snapshot or improves in-sample scores. Require:
- complete data coverage and explicit provenance;
- independent price-only baseline;
- chronological out-of-sample folds with labels purged by event horizon;
- realistic spread, slippage, latency and contract-roll costs;
- fold/regime stability, ablation and parameter perturbation;
- experiment count, PBO/DSR or an equivalent multiple-testing control;
- shadow run and rollback path.
