# Intraday-Oi — Price Path, Trade Plan and Execution Monitoring

Status: Draft design + implementation groundwork on
\`feat/price-path-options-briefing-20261226\`.

This change separates three different facts that must never be conflated:

1. A market price touched a proposed Entry/TP/SL level.
2. A broker accepted an order.
3. A broker reported one or more fills/deals and a position change.

Only the third category can confirm an actual filled position or actual realized P&L. The OHLC evaluator remains a paper/reconciliation model and must not be presented as a broker execution record.

## 1. Target architecture

\`\`\`text
Market Data Heartbeat (15m)
  ├─ OHLC M1/M5/M15/H1/H4 + source clock / gap / freshness checks
  ├─ Price Journey (1m / 5m / 15m / 1h)
  ├─ Technical structure (BOS / CHoCH / sweep / FVG / ATR / VWAP)
  ├─ Options positioning (Call/Put OI, Walls, Gamma Flip, Net GEX, expiries)
  ├─ Volatility / Greeks / Macro / Catalyst
  └─ Canonical DecisionObject + deterministic trade plan
             │
             ├── Paper Path Monitor (OHLC_TRIGGER_PROXY)
             │     ├─ Entry / TP / SL level touched in closed bars
             │     ├─ MFE / MAE / hypothetical R
             │     └─ Explicitly NOT a broker fill or realized P&L
             │
Broker / Terminal Event Adapter
  └─ ORDER_SUBMITTED / ACCEPTED / REJECTED / CANCELLED / EXPIRED
     DEAL IN / OUT / OUT_BY / INOUT
     POSITION_SNAPSHOT / SLTP_CHANGED
             │
             ▼
       Broker Event Ledger (append-only)
             │
       ├─ Order Projection (accepted / partial / filled / rejected)
       ├─ Position Projection (open / partial close / closed)
       ├─ Execution Reconciliation (volume / IDs / plan / TP reason)
       └─ Actual P&L (deal profit + commission + swap + fee)
             │
             ▼
       Plan Lifecycle + Event Notification Outbox
          ├─ Telegram: material execution events
          ├─ LINE: same fact, mobile compact
          ├─ Discord: operator / research detail
          └─ Reports: daily / weekly actual-vs-paper performance
\`\`\`

The broker event ledger is the source of truth for actual order/position facts. The immutable plan journal remains the source of the proposed geometry. The OHLC path remains useful for missed-fill / paper outcomes, but is stored and reported under a separate execution mode.

## 2. Identity model

| Identifier | Meaning | Rule |
|---|---|---|
| \`plan_id\` | One published strategy plan | Stable UUID from the plan journal. A revised plan is a new plan/version, not an overwrite of a filled trade. |
| \`client_order_id\` | Client-generated reference sent to the broker adapter | Prefer a deterministic reference derived from plan ID + leg number. |
| \`broker_order_id\` | Broker's order/ticket ID | One order can have multiple deals/fills. |
| \`broker_deal_id\` | Broker's individual execution/deal ID | Idempotency key for one fill/close event. |
| \`broker_position_id\` | Broker's position identifier | Aggregates all entry/exit deals for that open position. |
| \`broker_event_id\` | Unique adapter event identifier | Must be stable across retries. |
| \`account_alias\` | Non-sensitive account nickname | Never store passwords, tokens or raw account credentials in event payloads. |

The link \`plan_id → client_order_id → broker_order_id → broker_deal_id → broker_position_id\` must be preserved when the adapter has the values. An unmatched deal is still persisted, but flagged for reconciliation and must not be silently attached to the most recent plan.

A broker can use netting or hedging semantics. The adapter must normalize the broker's native identifiers and deal entry/exit semantics without assuming that one order always equals one position.

## 3. State machines

### 3.1 Proposed plan (strategy layer)

| State | Meaning |
|---|---|
| \`CREATED\` | Valid plan saved in the journal |
| \`PENDING\` | Waiting for its trigger/condition |
| \`TRIGGERED\` | Market condition became true; still not proof of an order |
| \`CONFIRMED\` | Strategy confirmation passed; still not proof of a broker order |
| \`INVALIDATED\` / \`EXPIRED\` / \`SUPERSEDED\` | Plan no longer eligible |

### 3.2 Broker order (execution layer)

| State | Evidence |
|---|---|
| \`SUBMITTED\` | Adapter reports submission with a broker order ID |
| \`WORKING\` | Broker acknowledges/accepts the order |
| \`PARTIALLY_FILLED\` | At least one entry deal; filled volume below requested volume |
| \`FILLED\` | Broker-reported entry deals account for requested volume |
| \`PARTIALLY_FILLED_CANCELLED\` etc. | Some volume filled, remainder rejected/cancelled/expired |
| \`REJECTED\` / \`CANCELLED\` / \`EXPIRED\` | Broker confirms terminal order state without a fill |

A price crossing the Entry level may cause a paper-path event; it cannot move a broker order to \`FILLED\`.

### 3.3 Broker position (execution layer)

| State | Meaning |
|---|---|
| \`OPEN\` | Broker reports positive open volume |
| \`PARTIALLY_CLOSED\` | Some exit deals exist while volume remains |
| \`CLOSED\` | Position volume is zero and the deal/snapshot evidence reconciles |
| \`RECONCILIATION_REQUIRED\` | Snapshot and deal ledger disagree, volume is impossible, or reversal semantics need manual review |

A position is not marked closed solely because an OHLC candle touched the stop/target. A broker snapshot with zero volume but no known entry history is not enough to fabricate an entry or realized P&L.

## 4. Event contract

Implemented in \`src/execution_monitor.py\`:

- \`ORDER_SUBMITTED\`, \`ORDER_ACCEPTED\`, \`ORDER_REJECTED\`, \`ORDER_CANCELLED\`, \`ORDER_EXPIRED\`
- \`DEAL\` with \`deal_entry=IN|OUT|OUT_BY|INOUT\`
- \`POSITION_SNAPSHOT\`
- \`SLTP_CHANGED\`

Required clocks are timezone-aware ISO-8601 timestamps. Required IDs vary by event type; a DEAL requires broker order, deal and position identifiers. Every event is allow-listed before persistence; untrusted raw broker payloads and credentials are not stored by the normalizer.

Idempotency uses \`(broker, account_alias, broker_event_id)\`. Duplicate deliveries are no-ops. Order and position projections are rebuilt from the event ledger rather than incremented by an at-least-once webhook, so retries do not double-count fills or profit.

### Fill aggregation

For entry deals \(i\), the volume-weighted average fill price is:

\[
P_{\mathrm{avg}} = \frac{\sum_i P_i V_i}{\sum_i V_i}
\]

The first fill timestamp is the event-time of the earliest entry deal, not the timestamp of the order submission or the next OHLC heartbeat.

### Partial exits and TP attribution

- \`open_volume = entry_volume - exit_volume\`, subject to reconciliation.
- A close is called TP1/TP2/etc. only when the broker marks the deal reason as Take Profit and the actual execution price is within instrument tick tolerance of the corresponding immutable plan target.
- A manual close at the same numeric price is not automatically called TP.
- Stop, manual, stop-out and reversal exits are distinct reasons.
- Multiple deals at the same TP level must aggregate volume and preserve each deal ID/time; they are not collapsed into one guessed fill.
- \`INOUT\` reversals require separate reconciliation; they are not treated as a simple close.

Realized net P&L is computed from broker-reported realized profit plus commission, swap and fees. R-multiple is not inferred from price alone: it is only publishable after the actual account-currency risk denominator and contract sizing are known.

## 5. Price-path and Options interpretation

The existing OHLC/Options stack remains the strategy evidence layer:

- M1 updates on each 15-minute heartbeat by default (\`TWELVEDATA_M1_REFRESH_MODE=every_heartbeat\`). Use \`hourly\` or \`off\` to conserve provider credits.
- Exact M1 clock windows are built for 1m, 5m, 15m and 1h. Windows require contiguous closed candles and a valid \`as_of\` clock; missing bars are PARTIAL and old bars are STALE.
- M5/M15/H1/H4 remain context and confirmation timeframes.
- Call/Put Wall reactions are based on closed M15 candles and are usable for the live thesis only within the configured freshness horizon.
- Gamma Flip, Net GEX and Gamma regime are modelled context, not observed dealer inventory.
- OI is a positioning snapshot unless a true intraday options transaction feed exists. It cannot reveal aggressor identity or prove a buyer/seller opened a position.
- OHLC prices stay in their source basis. CFD and futures are not mixed into an XAU/USD return window without an explicit basis conversion.

The narrative contract is: what price did over each window → which option level it tested → whether the closed bar accepted/rejected the level → how Gamma may alter the next move → what evidence would invalidate the view.

## 6. Delivery schedule

All display times are Asia/Bangkok (ICT, UTC+7), except exchange-local session anchors. The internal 15-minute heartbeat is a data refresh cadence, not a message cadence.

| Trigger | Telegram | LINE | Discord |
|---|---|---|---|
| 15m market heartbeat | Routine analyst message at 50m per-recipient cooldown | Compact digest according to channel policy; no routine chart flood | No routine heartbeat message |
| Material price/Wall/Gamma regime change | Included in next analysis unless a genuine lifecycle event occurs | Included in next digest | Compact structure pulse, existing cooldown/cap applies |
| First broker fill | Immediate high-priority lifecycle event; actual fill price/time/volume | Immediate compact lifecycle event | Immediate lifecycle event with broker IDs |
| Additional partial fill | Coalesce per order for 30–60 seconds; send only if aggregate fill status/volume changes materially | One compact update | One detailed update or coalesced event |
| Actual TP partial close | Immediate event with TP index, executed price, time and volume closed | Immediate compact event | Immediate event with Deal ID and remaining volume |
| SL / BE / manual close / stop-out | Immediate final outcome | Immediate final outcome | Immediate final outcome |
| SL/TP changed | Notify when broker confirms a material change | Compact update | Detailed update |
| Position snapshot | Internal reconciliation every heartbeat while open; one hourly digest if unchanged | No repeated unchanged snapshot | No repeated unchanged snapshot |
| Critical news | Existing immediate news alert path | Existing immediate news alert path | CRITICAL-only event phases |
| Session research | Existing routine / Daily Plan | Daily mobile digest | Asia 07:15 ICT; London 08:15 London local; NY 09:45 New York local |

Operational policy:
- Execution events bypass normal analyst cooldown, but must pass event idempotency and recipient authorization.
- Accepted/working order updates are primarily operator-facing; customers need not receive every broker acknowledgement.
- First Fill, genuine partial-close, TP, SL, stop-out and final close are material and immediate.
- Rapid split fills for one order are coalesced for 30–60 seconds before one consolidated update; all individual deals remain in the ledger.
- Unchanged position snapshots are not sent to customers. An hourly open-position digest can summarize current price, remaining volume, floating P&L, active SL/TP and last broker update.
- If broker event ingestion is delayed or down, mark monitoring as DEGRADED and show last broker event time; never backfill a supposed fill from market price.
- A discrepancy between deal ledger and position snapshot triggers an operator alert and suppresses confident realized-outcome claims.

## 7. Customer message examples

### Paper path (market candle touched a level)

> PLAN MONITOR — Price reached TP1 on OHLC
>
> Entry 2,650.00 · OHLC time 10:15 ICT
> PAPER PATH ONLY — not a broker fill or confirmed close.
> No broker Order ID / Position ID is available.

### Broker-confirmed entry fill

> PLAN MONITOR — Broker confirmed entry
>
> Average Fill 2,651.25 · First Fill 10:01:12 ICT · Filled 0.50 lot
> Order 10001 · Position 50001
> Remaining volume 0.50 lot · Latest floating P&L shown separately.

### Broker-confirmed partial TP

> POSITION UPDATE — TP1 partial close confirmed
>
> Executed 0.25 lot at 2,660.01 · Deal d-123
> Position remaining 0.25 lot · Realized net P&L includes commission/swap/fees.

If a broker does not report a close reason or the execution price does not match a planned TP within tick tolerance, use “partial close” rather than claiming TP1.

## 8. Database and security

Migration \`20261226190000_broker_execution_event_ledger.sql\` adds:

- \`trade_execution_events\`: append-only normalized event store
- \`trade_execution_orders\`: one projection per broker/account/order ID
- \`trade_execution_positions\`: one projection per broker/account/position ID

RLS is enabled; \`anon\` and \`authenticated\` receive no table privileges; the service role is the only database writer in this design. A real ingestion endpoint must authenticate the adapter, validate a signed request, rate-limit, reject oversized payloads, and never accept credentials in the event body. Use account aliases rather than exposing account numbers to customer channels.

## 9. Current implementation boundary / rollout gates

Implemented on this feature branch:
- M1 refresh policy and exact-window, closed-bar price path checks.
- Price-path and fresh-Wall evidence supplied to the shared market narrative.
- OI snapshot semantics separated from directional evidence.
- Paper lifecycle messages explicitly labelled as OHLC proxy, not actual execution.
- Provider-neutral broker event normalizer, idempotent event ledger writer, order/position aggregators and projection upserts.
- Additive SQL migration and unit tests for fill VWAP, partial exits, target proof, missing fill time and reconciliation mismatch.

Not yet connected:
- No MT5/Exness terminal adapter or authenticated broker webhook is connected to this repository.
- No account has been linked to the event contract. A broker bridge must send signed, deduplicated events before actual fills can appear.
- The new migration has not been applied to the live database.
- Actual execution events are not yet routed through the customer notification outbox; the current running lifecycle remains the OHLC paper-path monitor, now clearly labelled.

Deployment must be staged only after:
1. Review and apply the additive migration in a non-production environment.
2. Build and test the broker adapter against a demo account, including split fills, cancel-after-partial-fill, partial TP, SL, manual close, stop-out, and restart/replay.
3. Verify event signatures, duplicate delivery, clock conversion, account alias, netting/hedging behavior and snapshot reconciliation.
4. Run shadow mode for at least one full trading week; compare broker positions against event projections and reconcile every discrepancy.
5. Enable customer lifecycle notifications only after the outbox, recipients and delivery audit are verified.
6. Keep all order placement permissions disabled. This monitor is read-only; it must not send/modify/cancel a broker order.

No live database, broker account, customer recipient, scheduled job, secret or order-routing permission is changed by this PR.
