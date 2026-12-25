# Customer Delivery Format Matrix

Status: proposal / documentation only. This document is stacked on the Discord low-noise schedule in PR #227. It does not change message delivery, cooldowns, cronjobs, secrets, customer recipients, or Production behavior.

## 1. Design contract

All customer-facing platforms must describe the same underlying market state from the same canonical `DecisionObject` and the same eligible customer-news selection. The channel adapter may change structure, length, and media, but it must not change facts, trade direction, levels, confidence, event timestamps, or data-quality status.

1. **One source of truth:** market facts and any validated trade ticket come from the canonical decision/report builders. Platform formatters are presentation adapters, not independent analysts.
2. **Data truth before opinion:** every scheduled report shows its as-of time and data-truth/freshness status before interpretation. A degraded or stale source is labelled; missing values are not inferred.
3. **Fail closed on execution:** an invalid or incomplete trade ticket is rendered as `NO TRADE` / `WAIT` with the reason. Never fill Entry, SL, TP, or RR from an older report.
4. **Different channel jobs:** Telegram is the detailed working desk; LINE is the compact mobile digest; Discord is the session/research room and event stream.
5. **Events are not routine reports:** validated news and active-plan lifecycle events keep their own durable event identity and delivery path. A routine cooldown must not delay them.
6. **No duplicate payloads:** a deep-dive that already explains a structure change replaces the separate structure post only after that deep-dive is successfully delivered.
7. **Recipient authorization remains mandatory:** do not use public broadcast or fallback recipients to bypass customer authorization or the durable outbox.

## 2. Platform-by-time matrix

All times below are Asia/Bangkok (ICT). London and New York session times are converted from their IANA local timezones and move with DST.

| Platform | Time / trigger | Target payload | Media / message shape |
|---|---|---|---|
| Telegram | Routine analyst cycle; existing target cooldown 50 min per recipient | Full market analysis, data freshness, OI/GEX context, key levels, catalysts, then a separate deterministic trade plan | Two text sections plus the existing four-chart pack. In brief mode, retain the single decision-map brief and do not send a redundant ticket. |
| Telegram | Weekdays 08:30 | Daily Market Plan: session bias, top scenarios, key levels, scheduled high-impact events, invalidation conditions | One dedicated text report; it is not another routine analyst bundle. |
| Telegram | Validated customer news / economic-event phase | Headline, impact tier, event phase/time, Actual/Forecast/Previous when available, gold context and source | Immediate compact event message; deduplicate by canonical event + phase + recipient. |
| Telegram | Active trade-plan lifecycle transition | Plan ID, transition, current state, relevant price/stop/target evidence and realized R when available | Immediate operational update, independent of routine cooldown. |
| LINE | Routine analyst cycle; initially keep the existing cooldown while comparing volume | One mobile-first digest: market state, CFD/Futures, up to three key levels, current system stance, next catalyst and data health | One text message plus at most one decision-map / primary chart image. Do not repeat the entire Telegram narrative or ship three separate chart images by default. |
| LINE | Weekdays 08:30 | The same Daily Market Plan facts as Telegram, compressed to a mobile-readable version | One text message; no separate routine report in the same run. |
| LINE | Validated high/critical customer news | Headline, impact, local event time, Actual/Forecast/Previous, one-line market reaction/context | Immediate compact text, using the existing recipient-scoped outbox. |
| LINE | Active trade lifecycle | TP/SL/close/invalidation state change that materially affects an active customer plan | Immediate compact operational push through the existing LINE-scoped durable outbox; independent of digest cooldown. |
| Discord | Asia 07:15 | Overnight-to-Asia hand-off: price snapshot, bias/regime, 2-3 levels, next catalyst, current action status | One compact text post; no chart bundle. |
| Discord | London deep dive: 08:15 London local | Full market analysis, OI/GEX and structure evidence, customer-news context, trade plan, invalidation and what changes the thesis | One well-structured text report plus six individually labelled chart attachments. |
| Discord | New York deep dive: 09:45 New York local | Full US-session report, London-to-US delta, US catalysts, updated scenarios, trade plan and thesis invalidation | Same structure and six-chart sequence as London. |
| Discord | CRITICAL news at PRE_T15 / POST_T5 / BREAKING | Event facts and immediate market snapshot | One compact text post; never attach the six-chart deep-dive bundle. |
| Discord | Material structure transition | Previous state → new state, the observable trigger, affected levels and next confirmation condition | One compact text post; four-hour cooldown and max two per ICT day. Coalesce into a successfully delivered London/NY report. |
| Discord | Active plan lifecycle transition | Event type, plan ID, state transition, route/side, entry/current price, hit targets, R and evidence | Immediate operational post; deduplicate by plan-event identity. |
| Telegram + LINE + Discord | Saturday 10:00 weekly recap | Evidence-based market review, weekly range/return where available, OI/GEX changes, news reactions and completed-plan stats where the source archive supports them | One weekly digest per platform, adapted to channel limits. |
| Telegram + LINE + Discord | Sunday 19:00 next-week plan | Next-week calendar, high/medium impact catalysts, scenario map, important levels and risk conditions | One weekly plan per platform, adapted to channel limits. |

## 3. Message templates

Placeholders in braces are populated from the canonical report/decision object. If a field is unavailable, show an explicit unavailable marker or omit the optional line; never manufacture a value.

### 3.1 Telegram — routine analysis (message 1)

```text
OI BOT | XAUUSD MARKET ANALYSIS — {as_of_ict}
Data truth: {data_truth} | Source freshness: {freshness_summary}

สรุปภาพตลาด
{market_state_and_bias}
{what_changed_since_previous_report}
{main_counter_evidence}

Market snapshot
CFD {cfd} | Futures {futures} | Basis {basis}
OI {oi_summary} | Net GEX {net_gex} | Gamma {gamma_regime}
IV {atm_iv} | DTE {dte}

ระดับราคาที่ต้องจับตา
{support_levels}
{resistance_levels}
{gamma_flip_and_walls_if_validated}

Catalysts
{top_customer_news_and_next_event}

สิ่งที่จะทำให้มุมมองเปลี่ยน
{thesis_invalidation_or_confirmation}
```

### 3.2 Telegram — deterministic trade plan (message 2)

```text
OI BOT | XAUUSD TRADE PLAN — {as_of_ict}
สถานะ: {BUY / SELL / WAIT / NO TRADE}
ความมั่นใจ: {confidence} | หมดอายุแผน: {expires_at_ict}

{validated_entry_and_order_type}
{validated_stop_loss}
{validated_targets_tp1_to_tp5}
{risk_reward_and_risk_limits}
{entry_gate_and_confirmation_conditions}
{invalidation_conditions}

{if_no_valid_ticket: explicit_NO_TRADE_reason}
```

Four-chart order for the normal Telegram bundle:
1. QuikStrike OI source screenshot.
2. Gold Market Story / M15 positioning.
3. Gold Market Story H1 context.
4. Gold Price Action / SMC structure.

Optional brief mode stays a separate product: one concise analysis/decision map, without a repeated full trade ticket or the normal four-chart pack.

### 3.3 LINE — compact mobile digest

```text
XAUUSD | {as_of_ict} ICT
ข้อมูล: {data_truth} · ล่าสุด {freshness_summary}

ภาพตลาด: {market_state} | มุมมอง: {bias}
CFD {cfd} · Futures {futures}

ระดับสำคัญ
รับ: {top_support_1}, {top_support_2}
ต้าน: {top_resistance_1}, {top_resistance_2}
จุดเปลี่ยน: {gamma_flip_or_invalidation_level}

การตัดสินใจระบบ: {BUY / SELL / WAIT / NO TRADE}
{one_sentence_reason_and_confirmation}

ข่าวถัดไป: {next_relevant_event_and_ict_time}
เงื่อนไขที่ต้องระวัง: {one_key_risk}
```

LINE media policy:
- One decision map / primary chart at most for a routine update.
- Do not send the two gamma-table images and a separate source screenshot together on every cycle.
- Routine and Daily Plan digests are clipped safely to a single 4,700 UTF-16-unit text message; separate event/news feeds may still split at paragraph boundaries when longer.
- Daily and weekly posts use one compact text message unless a single image materially improves comprehension.
- Current implementation has a 50-minute channel cooldown shared through the existing notification setting. Do not change that value as part of a formatting-only rollout. A separate LINE cooldown can be evaluated later with its own configuration and delivery-volume evidence.

### 3.4 Discord — Asia pulse

```text
🌏 ASIA SESSION PULSE | {as_of_ict}
Data: {data_truth} · CFD {cfd} · Futures {futures}
Bias / regime: {bias} / {market_state}
Structure: {one_material_observation}
Key levels: {support_1} | {resistance_1} | {invalidation}
Next catalyst: {event_and_ict_time}
System stance: {BUY / SELL / WAIT / NO TRADE}
```

Keep it to one post. No generic market essay, no separate trade-plan card, and no image attachments.

### 3.5 Discord — London / New York deep dive

```text
{SESSION_TITLE} | XAUUSD | {as_of_ict}
Data truth: {data_truth} | Freshness: {freshness_summary}

EXECUTIVE READ
{three concise findings: bias, dominant driver, key risk}

1. MARKET STRUCTURE
{CFD / futures / basis}
{OI, GEX, gamma regime, flip and walls}
{volatility and liquidity evidence}

2. CATALYSTS
{top verified news, upcoming event times, Actual/Forecast/Previous if released}
{what has changed since the previous session report}

3. SCENARIOS
Primary: {scenario, trigger, target zone, invalidation}
Alternative: {scenario, trigger, invalidation}
No-trade condition: {explicit gate}

4. EXECUTION PLAN
{validated ticket or explicit WAIT / NO TRADE}
{entry, SL, targets, risk and expiry only when valid}

5. WHAT WOULD CHANGE THE VIEW
{observable confirmation / invalidation conditions}
```

Deep-dive attachment order:
1. Gamma overview.
2. Full gamma distribution.
3. QuikStrike OI source.
4. M15 Market Story.
5. H1 structure/context.
6. SMC / price-action structure.

Send each attachment as its own labelled Discord message, preserving the order. A missing required chart holds the scheduled deep-dive for retry; it must not hold compact critical-news, lifecycle, or structure alerts.

### 3.6 Event and operational alerts

**Critical news**
```text
{CRITICAL / BREAKING} | {headline}
Impact: {impact_tier} | Phase: {PRE_T15 / POST_T5 / BREAKING}
Event time: {event_time_ict} | Currency: {currency}
Actual: {actual_or_unavailable} | Forecast: {forecast_or_unavailable} | Previous: {previous_or_unavailable}
Gold snapshot: CFD {cfd} | Futures {futures}
System stance: {action} | Data: {data_truth}
Source: {source}
```

**Structure change**
```text
MARKET STRUCTURE CHANGE
Previous: {previous_signature}
Current: {current_signature}
Observed trigger: {material_trigger}
Affected level: {level_if_available}
Confirmation / invalidation: {next_condition}
This is a market-state update, not an instruction to open a trade.
```

**Trade lifecycle**
```text
TRADE PLAN UPDATE | {event_type}
Plan: {plan_id} | {previous_status} → {new_status}
Side / route: {side} / {route}
Entry: {entry} | Current: {current_price}
Stop: {active_stop} | Targets hit: {hit_tps}
Realized / open R: {r_multiple}
Evidence: {evidence}
```

## 4. Routing and duplication rules

| Event class | Telegram | LINE | Discord |
|---|---|---|---|
| Routine snapshot | Full report on recipient cooldown | Compact digest on channel cooldown | No heartbeat message |
| Daily plan | Dedicated full plan | Dedicated compact plan (target gap to close) | No daily duplicate |
| Critical scheduled news | Immediate event message | Immediate event message | Immediate only for CRITICAL PRE_T15 / POST_T5 / BREAKING |
| Ordinary new headline | Existing news/outbox route | Existing news/outbox route | No routine headline post |
| Material structure change | Included in next routine report unless execution state changes | Included in next digest | Compact alert, cooldown and daily cap |
| Active trade lifecycle | Immediate | Future extension only after outbox/tests | Immediate |
| London / NY deep dive | No duplicate session-specific report | No duplicate session-specific report | Full report + six charts |
| Weekly recap / next-week plan | Full text digest | Compact text digest | Full digest |

The same canonical event identifier can be observed on multiple platforms, but the claim and delivery audit remain channel- and recipient-scoped. A successful send on Telegram must not suppress a required LINE or Discord send.

## 5. Current implementation versus target

The following points were verified in the code path inspected for this proposal:

- **Telegram routine:** `src.telegram.send` renders a market-analysis section and a deterministic trade-plan section, then sends up to four chart images. Brief mode changes the bundle to a decision-map brief.
- **LINE routine:** `src.line.send` builds one compact text digest and at most one primary image (prefer QuikStrike screenshot, fall back to Gamma overview). It uses the canonical `DecisionObject` and clips safely by UTF-16 units to remain a single LINE message.
- **Daily plan:** Telegram retains the dedicated full plan. LINE now has `line.send_daily_plan`, a compact one-message Daily Plan renderer; the `daily_plan` run bypasses the routine LINE cooldown and does not also send the routine digest.
- **Discord sessions:** PR #227 adds the Asia/London/New York schedule and sends the detailed London/New York bundle with six labelled attachments; compact events are text-only.
- **Weekly:** `src.weekly_intelligence.send_weekly_report` already sends the weekly text report to Telegram, Discord, and LINE.

This PR defines the message contract. It does not silently claim that the target LINE formatter, LINE lifecycle alert, or LINE daily-plan routing are already implemented.

## 6. Rollout acceptance checklist

- [ ] Telegram normal mode renders exactly two customer text sections and the four images in documented order.
- [ ] Telegram brief mode remains concise and does not duplicate the full ticket or chart pack.
- [x] LINE routine renders one compact text message and at most one image; UTF-16 length is validated.
- [x] LINE daily-plan mode sends the dedicated plan and does not also send the routine analyst bundle in the same run.
- [ ] Each platform displays the same decision action, as-of time, source freshness, price levels and validated ticket for the same observation.
- [ ] Missing/stale market data causes explicit degraded status; no old Entry/SL/TP is replayed.
- [x] Critical news and active LINE lifecycle messages bypass routine cooldowns and use recipient-scoped idempotency.
- [ ] Discord Asia is text-only; London/New York send all six charts in the documented order.
- [ ] Discord missing charts hold only a scheduled deep-dive, not compact event alerts.
- [ ] Weekly recap and next-week plan are delivered once per platform and retain platform-specific rendering.
- [ ] Run a live-like one-week volume comparison before enabling any new LINE lifecycle or cooldown policy.

## 7. Scope boundary

This document does not authorize or perform a Production rollout. No cronjob.org settings, GitHub scheduled triggers, secrets, customer registry, Supabase schema, trading permissions, or live delivery settings are changed here. The implemented first step is the LINE compact/daily formatter plus outbox-routed lifecycle delivery. Remaining rollout work is preview snapshots for Telegram and Discord, followed by a live-like one-week volume comparison before Production activation.
