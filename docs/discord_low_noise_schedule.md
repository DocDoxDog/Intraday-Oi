# Gold analysis and Discord delivery schedule

All times shown to readers are Asia/Bangkok (ICT, UTC+7). Session anchors are
calculated in the exchange's own IANA timezone, so London and New York follow
DST automatically. The runtime still receives a 15-minute heartbeat; that
heartbeat is a data-refresh cadence, **not** a Discord notification cadence.

## Cadence overview

| Layer | Schedule | Output / purpose |
|---|---|---|
| Market data + internal analysis | Every 15 minutes while the external scheduler is active | Refresh price, futures, OI/GEX, technical frames, news/event state and persistence. No routine Discord message per heartbeat. |
| Telegram standard analyst report | Per-recipient cooldown: 50 minutes in the live workflow | Frequent operational view for subscribed recipients. Event/outbox news and active-plan lifecycle updates remain independent of the routine cooldown. |
| Weekday morning plan | Mon-Fri 08:30 ICT | Daily event-risk and market plan; current `daily-market-intelligence.yml` job. |
| Asia Discord pulse | 07:15 ICT (09:15 JST) | One compact text-only session pulse; no chart bundle. |
| London Discord deep dive | 08:15 London local: 15:15 ICT in GMT season, 14:15 ICT in BST season | Full market analysis + trade plan + six chart attachments. |
| New York Discord deep dive | 09:45 New York local: 21:45 ICT in EST season, 20:45 ICT in EDT season | Full US-session report + six chart attachments. |
| Critical news Discord alert | Only CRITICAL events at PRE_T15, POST_T5, or BREAKING | One compact text alert with event time, Actual/Forecast/Previous and market snapshot; no chart bundle. |
| Structure-change Discord alert | Four-hour cooldown, maximum two per ICT calendar day | Compact text-only state transition; not a trade instruction. |
| Active trade lifecycle | On validated plan lifecycle transitions | Immediate event update (entry/TP/SL/close/invalidation), deduplicated by plan event identity. |
| Weekly recap | Saturday 10:00 ICT | Full evidence-based weekly recap to Discord. |
| Weekly plan | Sunday 19:00 ICT | Full next-week scenario and calendar plan to Discord. |

## Why this split

- The 15-minute heartbeat stays frequent enough to refresh evidence and catch
  economic-event windows without turning every scrape into a notification.
- Asia is a short pulse because it is useful as a hand-off/context check, but
  it does not need six charts.
- London and New York are the two main detailed Discord hand-offs. They wait
  15 minutes after their local open to avoid anchoring the report to the first
  noisy opening ticks.
- High-impact news is time-critical but should not create a second full report.
  It is therefore a compact alert, separate from the scheduled deep dives.
- Structure transitions are useful only when they are materially different.
  A four-hour cooldown and two-per-day ceiling prevents an unstable signature
  from flooding Discord. If a London/New York deep dive is already due in the
  same heartbeat, its full structure section replaces the separate pulse.
- A plan lifecycle event is operationally different from commentary and
  remains immediate; a TP/SL/invalidation update must not wait for a digest.

## Clock and market controls

- Tokyo uses `Asia/Tokyo`; London uses `Europe/London`; New York uses
  `America/New_York`. No fixed UTC offset is used for those sessions.
- Session events only run on weekdays and are suppressed for dates recognised
  by `src.market_calendar.is_holiday_closed()`.
- The session due window is intentionally wider than one scheduler tick so a
  slightly delayed 15-minute heartbeat can still deliver the event once.
  Durable event keys prevent a repeat inside the same ICT date.
- The currently maintained holiday set is not a complete live exchange
  calendar. Add exceptional full closures to `OI_MARKET_HOLIDAYS` and review
  the year-end schedule when rollover dates change.
- The external cronjob.org dispatch remains the primary 15-minute heartbeat.
  The GitHub `*/15` schedule is recovery only and skips if a recent external
  dispatch exists. Do not add another independent 15-minute scheduler.

## Operating limits and expected volume

On an ordinary weekday with no critical news or lifecycle events, Discord
receives at most three session updates: one short Asia pulse and two detailed
reports (London and New York). Structure alerts are capped at two additional
compact posts per ICT day. Critical news and genuine plan lifecycle events can
add messages, but neither replays the full six-chart report.

Telegram keeps its existing more frequent routine cadence. Its event/news
outbox and plan lifecycle delivery remain independent, so moving Discord to a
lower-noise schedule does not delay Telegram's operational alerts.

## Rollout

This schedule is implemented as a Draft PR stacked on the news-pipeline PR.
It changes Discord delivery behavior only; it does not change cronjob.org,
GitHub Actions schedules, Supabase, Telegram cadence, trading permissions, or
the live Production runtime. Validate one full week of London/New York
delivery, DST boundaries, a critical-news pre/post pair, and active-plan
lifecycle updates before merging and deploying.
