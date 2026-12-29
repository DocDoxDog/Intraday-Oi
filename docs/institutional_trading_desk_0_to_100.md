# Intraday-Oi Institutional Trading Desk — 0 to 100 Roadmap

**Purpose:** turn the existing OI bot into an auditable institutional-style research and delivery desk. This plan is additive to the existing deterministic execution engine. It does not authorize broker orders or weaken market-data, basis, risk, or entitlement gates.

## Operating architecture

`SOURCE → POINT-IN-TIME DATA → QUALITY GATES → MARKET STATE → THESIS → SCENARIO / CONTRADICTION → RISK GATE → CUSTOMER NARRATIVE → OUTBOX → CHANNEL → DELIVERY AUDIT → OUTCOME / CALIBRATION`

## Completion gates

| Stage | Workstream | Completion evidence |
|---|---|---|
| 0–10 | Source contracts | Every price/Options/news source has timestamp, instrument, coordinate basis, provenance and limitations. Twelve Data remains the only canonical XAU/USD price feed. |
| 10–20 | Data quality | Freshness, completed-bar, missing-field, stale-source and basis-alignment tests fail closed. |
| 20–30 | Market structure | H4/H1 thesis, M15/M5 tactical structure, liquidity sweeps and auction value are point-in-time and reproducible. |
| 30–40 | Thesis engine | One primary thesis, evidence, contradictions, bull/bear alternatives, invalidation and next observation; no change to entry authority. |
| 40–50 | Options context | GEX/IV/OI/DEX are contextual; OI is not aggressor flow and GEX is not actual dealer inventory. |
| 50–60 | Cross-domain confluence | Gamma, Auction and Liquidity proximity clusters require fresh XAU/USD price and explicitly aligned options coordinates. Clusters are not directional probabilities or entries. |
| 60–70 | Execution safety | Existing validated setup, RR, stop, target, freshness, lifecycle and risk gates remain the sole execution authority. Paper/OHLC touches are not broker fills. |
| 70–80 | Delivery reliability | Per-recipient authorization, quarantine, idempotent outbox, retry/recovery, notification cooldown, Telegram and LINE audits. |
| 80–90 | Operational observability | Independent watchdog checks actual scrape-job outcome and persistence gate, and dispatches recovery when stale/failed. |
| 90–100 | Production qualification | Repeated live heartbeats, successful persistence, observed channel receipts, no duplicate sends, data lineage, drift/latency dashboards and documented rollback. |

## Implemented in this change set

- Deterministic Gamma × Auction × Liquidity confluence engine with source freshness and basis-alignment gates.
- Canonical completed-M15 Auction context is attached to market state and reused by thesis/desk narration.
- Thesis now records Value Area context, Acceptance contradictions, confirmation conditions and cross-domain level clusters without changing trade permission.
- Invalid Telegram recipient IDs are filtered after all authorization sources, including env allowlists and cached IDs.
- Telegram quarantine IDs are redacted from logs and persisted encrypted across GitHub Actions runners.
- Independent 5-minute pipeline watchdog checks the actual `scrape` job and its Supabase persistence-gate step, then sends a recovery `repository_dispatch` on stale/failed runs.
- Regression tests cover basis, freshness, confluence, thesis contradictions, recipient quarantine and watchdog decisions.

## Production acceptance criteria

The system is not considered 100% operational merely because code merged or CI passed. Production acceptance requires:
1. At least 3 consecutive live scrape cycles with a Twelve Data timestamp inside the allowed freshness window.
2. A completed and successful Supabase persistence gate after each live run.
3. Recipient-level Telegram delivery receipts for authorized recipients and a clear LINE registry status.
4. No repeat attempts to permanently quarantined recipients.
5. No duplicate outbox sends after retry/recovery.
6. Technical chart, thesis, levels and message all trace back to the same snapshot ID.
7. Every generated order remains blocked unless the existing deterministic execution and risk gates approve it.

## Explicit limitations

- Twelve Data Spot/CFD reference is not a broker execution quote.
- QuikStrike option strikes are not plotted or compared with Spot unless the repository's basis-alignment contract explicitly validates a common coordinate.
- CME/Forex Factory/BLS or model-provider outages lower the relevant evidence quality; no synthetic values are substituted.
- TPO is time-at-price, not traded volume.
- A model narrative or an OHLC target touch is not a broker fill.
- The watchdog can request an analysis run; it cannot guarantee a third-party provider, Telegram, LINE or Supabase will be available.

## Rollback

- Revert the PR if CI, schema, chart rendering or runtime behavior regresses.
- Disable only the watchdog workflow if its API permission/rate budget is misconfigured; keep the existing scrape workflow's 15-minute recovery heartbeat.
- Do not disable data freshness, basis alignment, customer entitlements, outbox claims, risk gates or lifecycle invariants to restore apparent availability.
