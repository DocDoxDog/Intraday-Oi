# Analyst Companion and Trade-Plan Lifecycle V1

## Objective

Intraday-Oi should behave like a disciplined fund-level analyst sitting beside the operator, not like a stateless signal formatter. The system must preserve the current trade-plan presentation while making each plan continuous, auditable, and measurable from creation through outcome.

This design separates four concerns:

```text
Market observation → Analyst thesis → Trade plan lifecycle → Channel delivery
```

Telegram and Discord are delivery surfaces. They are never the source of truth for plan state.

## Design principles

1. **One plan, one identity.** A plan keeps one `plan_id` throughout its lifecycle. A new heartbeat must not create a new plan merely because the analysis was refreshed.
2. **Analysis is not execution.** A bearish thesis can remain valid while the trade plan is still waiting for its trigger. `BIAS=BEARISH` does not imply `ACTION=SELL_NOW`.
3. **State transitions are first-class events.** The database records `PENDING → TRIGGERED → CONFIRMED → RUNNING → TP1_HIT → CLOSED`, not only the last row.
4. **Delivery is idempotent.** Telegram/Discord may retry, but one plan event is delivered at most once per channel/recipient unless an operator explicitly requests a resend.
5. **Outcome truth is conservative.** Unfilled invalidated plans are not losses. Ambiguous OHLC bars are not silently classified as wins.
6. **The analyst must challenge its own thesis.** Every brief contains evidence for, evidence against, the condition that changes the view, and the next observable event.

## Canonical objects

### AnalystBrief

The current market interpretation. It contains header metrics, observations, judgment, evidence, base/alternative cases, invalidation, and data quality. It is refreshed every heartbeat but does not automatically create a new trade plan.

### TradePlan

An actionable conditional setup derived from an AnalystBrief. It contains immutable identity and versioned mutable fields such as entry, stop, targets, expiry, and lifecycle status.

### PlanEvent

An append-only record of a lifecycle transition or material plan revision. Examples: `PLAN_CREATED`, `TRIGGER_TOUCHED`, `ENTRY_CONFIRMED`, `TP1_HIT`, `INVALIDATED`, `EXPIRED`, and `PLAN_CLOSED`.

### DeliveryReceipt

A channel-specific record for a PlanEvent. This prevents duplicate Telegram/Discord notifications without coupling persistence to message delivery.

## Lifecycle state machine

```text
CREATED → PENDING → TRIGGERED → CONFIRMED → RUNNING
   │         │          │           │          │
   └─────────┴──────────┴───────────┴──────────┴→ INVALIDATED
   │
   └→ EXPIRED

RUNNING → TP1_HIT → TP2_HIT → TP3_HIT → CLOSED
RUNNING → BREAKEVEN → TPx_HIT / SL_HIT / CLOSED
RUNNING → SL_HIT → CLOSED
```

`INVALIDATED`, `EXPIRED`, `SL_HIT`, and `CLOSED` are terminal states. A replacement thesis receives a new plan identity and references the old plan with `superseded_by`; it must not mutate the old plan into a different historical thesis.

## Reconciliation cycle

On every market heartbeat:

1. Build the canonical market snapshot and AnalystBrief.
2. Load non-terminal plans for the instrument.
3. Replay eligible OHLC bars from each plan's `as_of` through the latest closed bar.
4. Apply the deterministic transition rules.
5. Append only new events using an idempotency key.
6. Update the plan's current projection.
7. Build delivery jobs from newly appended events.
8. Send Telegram/Discord updates independently.
9. Record delivery receipts and retry failures without re-evaluating the plan.
10. Run outcome aggregation only for terminal plans.

Persistence occurs before delivery. A successful message must never be the only record that a plan existed.

## Outcome semantics

| Outcome | Meaning | Performance treatment |
|---|---|---|
| `NOT_TRIGGERED` | Expired without entry | No trade, not a loss |
| `INVALIDATED` | Thesis failed before entry | No trade, record thesis failure |
| `STOP` | Filled plan reached stop | Loss / negative R |
| `TARGET_1`…`TARGET_5` | Filled plan reached target | Partial or terminal positive R |
| `BREAKEVEN` | Filled plan exited at entry | Zero R |
| `AMBIGUOUS_OHLC` | Same bar touched incompatible levels and order cannot be inferred | Exclude from win/loss aggregate |
| `SUPERSEDED` | Replaced by a new thesis before fill | No trade, preserve lineage |

The evaluator must never infer broker fills, spread, slippage, or aggressor side from OHLC-only evidence. Those fields remain explicitly unavailable unless an approved source supplies them.

## Channel contracts

### Telegram

Telegram keeps the current trade-plan card and receives only material lifecycle updates:

- New plan created
- Trigger touched
- Entry confirmed
- TP/SL/breakeven transition
- Invalidation, expiry, or closure

It does not create plan state, calculate outcomes, or serve as the journal. The message renderer reads the canonical `TradePlan` projection and `PlanEvent`.

### Discord

Discord uses the same plan identity and event but adds:

- previous and new state
- evidence used for the transition
- why the thesis strengthened or weakened
- what would change the analyst's mind
- outcome review after closure

Discord must not rebuild a second trade plan.

## Database model

`trade_plan_journal` remains the current projection and compatibility surface. `trade_plan_events` is append-only event history. `trade_plan_delivery_receipts` is channel delivery state.

The next implementation phase should add an `analyst_thesis_memory` projection so that market context can persist without turning every analysis heartbeat into a new trade ticket.

## Acceptance criteria

- Replaying the same heartbeat twice produces zero new events on the second run.
- A plan keeps the same `plan_id` while entry/stop/targets remain materially unchanged.
- A changed thesis closes or supersedes the old pending plan with an explicit event.
- `INVALIDATED` before entry is not counted as a trading loss.
- Telegram retries do not duplicate a plan update for the same recipient/event.
- Terminal outcomes include an evidence snapshot and deterministic outcome classification.
- Existing trade-plan rendering remains available during migration.
