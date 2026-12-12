# Research Evidence, Point-in-Time and Paper Execution Gates

## Scope

This module set is research-only. It does not create alpha, send broker orders or change production trade permissions. It evaluates whether an evidence sample is sufficiently well-formed to move to a paper-validation stage.

## Promotion contract

A research report must provide:
- OOS R-multiples and chronological OOS duration;
- PBO when a rectangular strategy-by-time-block matrix is available;
- an explicit count of the strategy/parameter trials considered (or a matrix whose row count defines it);
- a point-in-time audit failure rate;
- drawdown and cost-degradation measurements.

The Deflated Sharpe Ratio uses the number of strategy trials, not the number of trades. Missing trial count leaves DSR unavailable and blocks paper eligibility.

Point-in-time validation requires an availability clock (`as_of`, `observed_at`, `captured_at` or `retrieved_at`) no later than the event time. Publication time is checked separately. News items need a retrieval/observation clock as well as a publication time; observed structural/options/liquidity nodes require their own observation time. Missing availability metadata fails closed.

A report may be:
- `DATA_INSUFFICIENT`: no usable OOS sample;
- `RESEARCH_ONLY`: one or more research or point-in-time gates fail;
- `PAPER_ELIGIBLE`: every configured research/PIT gate passes;
- `LIVE_ELIGIBLE`: paper gates plus the configured live evidence thresholds pass.

These are evidence stages, not recommendations or guarantees of future profitability. A strategy marked PAPER_ELIGIBLE still requires human review and a separately authorized paper environment.

## Paper execution assumptions

- Paper orders require `execution_ready`, risk status PASS and no explicit blocking `trade_permission`.
- Paper orders require an explicit supported `order_type` (`MARKET` or `LIMIT`); stop/stop-limit execution is rejected until trigger-path simulation is implemented.
- An explicit permission such as `WAIT_CONFIRMATION` overrides an `execution_ready` flag. Legacy routes without a permission field may use the old readiness/risk fallback, but remain paper-only.
- A quote must be timestamped at or after order submission plus modeled latency.
- A non-marketable limit order returns `NO_FILL`; it is never filled at its requested limit merely because no newer quote is supplied.
- Spread cost is the distance from mid to the executable bid/ask. Slippage cost is only adverse movement beyond that BBO. Both are per-unit amounts and are not double-counted.
- A limit price caps the worst simulated execution price. No partial-fill, queue-position or market-impact calibration is claimed.

## Database boundary

This change intentionally does not include or apply a Supabase migration. The connected Supabase project identity could not be matched to the Supabase endpoint masked in Intraday-Oi's GitHub Actions secrets. The original research PR also references a different historical Supabase project. Database schema and persistence work must wait until the exact project is verified; no customer data or OI data is deleted or altered by this change.

## Validation

The workflow adds a blocking job for Ruff lint/format, Pyright and focused evidence/PIT/paper-execution tests. A successful job confirms code contracts only; it does not establish a profitable trading edge.


## Active-trade replay invariant

When a plan has transitioned from `PENDING` to `RUNNING` (or a secured/trailing state), the persisted `entry_hit_at` is the boundary between an unfilled pending order and an active position. Historical M5 bars earlier than that timestamp must never contribute to stop/target outcomes, MFE or MAE. The entry bar itself is replayed from its conservative OHLC path so a stop touched before the entry trigger is not counted as a trade loss, while a stop touched after the trigger in the same bar remains countable. If timestamp precision prevents reconstructing the fill segment, the remainder of the fill bar is excluded and later bars remain eligible.

If an active-state row has no `entry_hit_at`, the replay must reconstruct an entry from post-plan OHLC data; it must not assume the position was open from the first available bar. If no fill can be reconstructed, the path remains unscored rather than manufacturing an outcome.
