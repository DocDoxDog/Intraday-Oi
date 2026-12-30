# XAUUSD Institutional Trading Desk — 0 to 100 Delivery Roadmap

**Status date:** 2026-12-29 (ICT)  
**Scope:** Intraday-Oi production pipeline, market intelligence, customer delivery, paper/broker execution observability and research feedback.  
**Operating principle:** deterministic data and risk authority; AI is a bounded analyst, never execution authority.

## Executive status

The repository already contains substantial components. This roadmap is a gap-closure plan, not a proposal to rebuild existing engines.

### Verified production baseline (2026-12-29)

- Supabase project `rkrzwvplorbwvzgpcokw` is `ACTIVE_HEALTHY`, PostgreSQL 17, ap-southeast-1.
- Read-only live schema inspection found 37 public tables. All 21 tables classified as core by `scripts/supabase_schema_preflight.py` exist.
- Latest completed live scrape inspected: run `52494038869` (repository_dispatch), success. Its logs report `SUPABASE_TABLE_PREFLIGHT status=HEALTHY critical=HEALTHY checked=36/36 project_identity=MATCH` and `SUPABASE_PERSISTENCE_GATE=PASS`.
- Telegram analyst delivery succeeded to the cached/allowlisted recipients in that run. The Supabase `customers` table currently has zero rows; runtime reports degraded customer registry and uses its existing authorized fallback/cache path. LINE has no authorized `line_user_id` recipients and was skipped.
- The live pipeline recovered a stale Twelve Data quote by refreshing the canonical XAU/USD price; the refreshed quote was about 97 seconds old at use. A later price refresh was also recorded.
- QuikStrike session validation failed once and self-healed by refreshing the URL. CME quote/volume endpoints and several BLS/Forex Factory feeds returned HTTP 403. CFTC COT refresh was unavailable in that run.
- Gemini narrative generation returned HTTP 429 (free-tier input token/minute quota). Deterministic fallback/audit allowed the pipeline to continue; this is a provider-capacity issue, not permission to weaken validation.
- Read-only SQL confirmed `ensure_rls` remains attached to `public.rls_auto_enable()`, SECURITY DEFINER, `search_path=pg_catalog`, with EXECUTE grants only for `postgres` and `service_role`; no direct anon/authenticated grant was observed.
- Live migration history contains seven entries, including four baseline migrations and the RLS grant hardening. The current repository migration directory contains a different, longer historical sequence. Schema presence is now much healthier, but migration reproducibility/drift is not closed until the baseline and repo history are reconciled.

These are point-in-time observations. A green GitHub Actions run alone is not proof of all feeds, customer channels or broker execution being healthy.

## Definition of 100%

The desk is 100% ready only when all of the following are true:

1. Every critical input has source, symbol/contract, timestamp, age, basis, quality and lineage.
2. Every market conclusion is reproducible from a versioned deterministic evidence object.
3. AI may explain or challenge evidence but cannot alter validated direction, entry, stop, targets, size or execution permission.
4. A trade plan has explicit activation, invalidation, expiry, cancellation and outcome states.
5. Customer delivery is recipient-authorized, idempotent, observable and recoverable on every supported channel.
6. Paper outcomes are point-in-time, cost-aware and independently audited; broker fills are only reported from broker-confirmed events.
7. Calibration and strategy promotion require out-of-sample evidence and explicit gates.
8. A single dashboard/runbook shows live health and the exact reason for every degraded component.

## 0–100 work breakdown

| Phase | Weight | Scope | Exit gate |
|---|---:|---|---|
| 0. Baseline and safety | 0–10 | Inventory live code, production project identity, secrets presence (names only), permissions, source contracts and execution boundaries. | Read-only audit and a signed-off system-of-record map. |
| 1. Runtime continuity | 10–20 | External heartbeat, missed-run watchdog, concurrency, retry/idempotency, emergency delivery and persistence gate. | Two consecutive scheduled cycles healthy; stale/failed cycles trigger one bounded recovery; no duplicate active scrape. |
| 2. Persistence and schema | 20–30 | Reconcile migration ledger, baseline SQL, schema, RLS, RPC grants, PostgREST cache, backups and retention. | Clean-room migration replay matches production; all core table/RPC contracts pass; RLS negative tests pass. |
| 3. Market-data integrity | 30–40 | Twelve Data as sole canonical spot/OHLC authority; per-timeframe freshness/gap checks; QuikStrike OI freshness; source outage and session rollover handling. | Every field is FRESH/STALE/UNAVAILABLE with provenance; stale data cannot create new-entry permission. |
| 4. Technical and auction structure | 40–50 | H4/H1/M15/M5 structure, BOS/CHOCH, sweep, FVG, session levels, TPO/Market Profile and acceptance/rejection. | Closed-bar-only reproducible signals; no repainting; contradictory timeframes explicitly represented. |
| 5. Options and gamma intelligence | 50–60 | OI/ΔOI semantics, GEX regime, Gamma Flip, walls, expiry/rollover, IV/expected move and basis alignment. | No OI-as-volume or aggressor claims; cross-basis overlays suppressed; expiry and freshness gates pass. |
| 6. Thesis and scenario engine | 60–70 | Primary thesis, alternative thesis, evidence weighting, contradictions, catalyst/news and explicit change conditions. | Each report answers what is happening, why, what changes the view and what invalidates it. |
| 7. Risk and plan lifecycle | 70–80 | Deterministic risk, one active route, order-state lifecycle, paper proxy labeling, broker event contract and reconciliation. | No LLM can mutate the immutable plan; no OHLC touch is called a fill; no broker claim without broker evidence. |
| 8. Desk delivery and UX | 80–90 | Human desk voice, concise platform-specific renderers, customer entitlements, LINE/Telegram routing, outbox, retry, dedupe and delivery receipts. | Every authorized recipient/channel has delivery proof or a clear reason; no raw telemetry or fabricated confidence. |
| 9. Learning and operations | 90–100 | Paper outcome ledger, MAE/MFE, R-multiple, calibration, news reaction, drift monitoring, incident runbooks and release gates. | Walk-forward evidence and calibration gates pass; rollback and incident drills succeed; production scorecard remains green. |

## Detailed implementation sequence

### P0 — close reliability blockers before adding more intelligence

1. **Customer registry recovery**
   - The production `customers` table has zero rows at the audit timestamp. Do not fabricate customer records or copy IDs from logs.
   - Reconcile authorized Telegram recipients and LINE user IDs from the owner-controlled source of truth.
   - Confirm opt-in, entitlement, channel preference and identity mapping for each record.
   - Add a read-only report for registry count, active entitlement count, missing channel identifiers and duplicate identifiers. Never print recipient IDs.
   - Keep current emergency/allowlisted fallback bounded and explicitly labelled; remove hardcoded recipient fallback only after the canonical registry is populated and verified.

2. **LINE channel restoration**
   - Obtain/confirm the intended LINE OA user IDs through an authorized follow/friend or group-join flow.
   - Populate only verified opt-in recipients and validate Push/Broadcast policy.
   - Send a controlled test to an owner-approved destination, then verify delivery receipt and dedupe.

3. **AI provider capacity**
   - Track 429 by provider/model/task and expose cooldown/retry-after telemetry.
   - Use deterministic analyst output when provider quota is exhausted. Do not retry in a tight loop, silently swap to an unapproved model, or elevate confidence.
   - Benchmark any paid/alternate provider before changing production routing.

4. **Feed reliability**
   - Preserve Twelve Data as the single canonical XAU/USD price source. Keep source refresh and quote age visible.
   - Repair QuikStrike session refresh only through authorized fresh session discovery.
   - Treat CME/BLS/Forex Factory 403 and unavailable COT as missing sources; add validated alternatives only after licensing and field-equivalence checks.
   - Show which evidence is missing and lower confidence/disable affected conclusions.

5. **Archive concurrency**
   - GitHub archive conflicts must not affect live analysis or Supabase authority.
   - Add conflict/retry telemetry and ensure archive jobs never overwrite newer main commits.

### P1 — complete reproducibility and risk controls

6. Reconcile production migration history with repository migration files. The current live baseline names do not match the checked-in historical migration filenames. Create a reviewed, ordered baseline/reconciliation package; do not replay an empty-database bootstrap onto production.
7. Validate RLS on every public table, service-role-only access to delivery outbox, function ACLs, event triggers and negative access tests.
8. Validate source timestamps and bar completion for all timeframes. Persist source and as-of metadata with every snapshot and plan.
9. Verify that price/Options strike coordinates are never compared unless an explicit conversion contract passes.
10. Lock plan immutability from deterministic risk engine through all renderers and notification channels.

### P2 — institutional analyst quality

11. Unify all narrative paths behind one canonical thesis object; remove duplicated or contradictory summaries.
12. Generate a primary thesis plus one alternative, with evidence for/against and explicit invalidation.
13. Keep technical, auction, options, liquidity and macro evidence separated by source quality and timeframe.
14. Add event-driven update rules: material thesis change, level invalidation, data degradation, plan activation, target/stop proxy event and confirmed broker event.
15. Produce platform-specific reports from the same decision object: Telegram detailed desk note, LINE compact note, dashboard full map. Never independently recalculate the plan in a renderer.

### P3 — measured learning and controlled execution

16. Record every published thesis and plan before outcomes are known.
17. Evaluate paper outcomes using closed OHLC bars with spread/slippage assumptions and explicit ambiguity handling.
18. Report expectancy, profit factor, drawdown, win rate, MAE/MFE, time-to-target, missed MFE and regime-conditioned performance.
19. Calibrate confidence only on a sufficient, point-in-time sample; do not promote a model on in-sample results.
20. Keep broker adapter disabled until signed/authenticated events, account mapping, idempotency, partial fills, fees, position reconciliation and demo-account shadow tests pass.

## Release gates

- **G0 — Data:** canonical source, timestamp, freshness and basis pass.
- **G1 — Evidence:** all displayed levels and claims trace to source-backed fields.
- **G2 — Decision:** deterministic plan and risk gate pass; contradictions are visible.
- **G3 — Delivery:** recipient is authorized; outbox claim is acquired; provider result is recorded.
- **G4 — Outcome:** paper/broker outcome evidence is correctly labelled and reconciled.
- **G5 — Promotion:** out-of-sample statistical evidence, stability and rollback criteria pass.

A failure at G0–G3 blocks the affected action. It must not be converted into a guessed price, invented recipient, false fill, or stronger confidence.

## Current blocker register

| Priority | Blocker | Evidence | Required owner action |
|---|---|---|---|
| P0 | Empty customer registry | Live `customers` count = 0; latest run used authorized cached/allowlisted Telegram fallback. | Restore verified opt-in customer/channel records. |
| P0 | LINE has no recipients | Latest live run: no authorized `line_user_id`; LINE skipped. | Supply/verify LINE identities and consent. |
| P1 | Migration reproducibility | Production has 7 migration-ledger entries; checked-in migration directory has 24 differently named historical files. | Reconcile baseline SQL and migration ledger before declaring schema lifecycle complete. |
| P1 | AI quota | Latest run received Gemini HTTP 429; deterministic fallback continued. | Capacity/rate-limit plan and benchmarked routing. |
| P1 | External feed access | CME and BLS/Forex Factory returned 403; COT refresh unavailable in inspected run. | Authorized access or validated licensed alternatives. |
| P2 | QuikStrike session stability | One expired ObjectStore session; self-refresh succeeded. | Monitor recurrence and session refresh success rate. |
| P2 | GitHub archive conflict | Optional archive hit concurrent main update; no force-push attempted. | Improve archive retry and conflict observability. |
| P2 | Broker-confirmed execution | Broker adapter is not connected; OHLC lifecycle remains paper proxy. | Keep broker execution claims disabled until adapter gates pass. |

## Operator runbook

1. Check latest `Scrape OI Intraday` run and confirm both scrape and final persistence gate.
2. Check watchdog state; distinguish `IN_PROGRESS`, `STALE`, `PERSISTENCE_DEGRADED`, `CODE_OUTDATED` and `SCRAPE_FAILED`.
3. Check Twelve Data price timestamp and M1/M5/M15/H1/H4 bar freshness.
4. Check QuikStrike session, options snapshot timestamp, selected expiry and OI availability.
5. Check Supabase project identity, core table preflight, RLS and outbox RPC health.
6. Check Telegram and LINE recipient counts/entitlements and provider delivery receipts. Do not paste recipient identifiers into logs or reports.
7. Check LLM provider quota/latency and confirm deterministic fallback if unavailable.
8. Check paper-plan lifecycle and broker evidence separately.
9. If any critical gate fails, preserve last known data as explicitly stale and block new entries; continue safe diagnostics and permitted emergency communications.

## Non-negotiable controls

- No direct broker order placement, modification or cancellation in this programme.
- No production DDL, RLS/ACL change, recipient import or secret rotation without a reviewed change and the correct owner-authorized source.
- No production migration until the exact target project identity and migration plan are verified.
- No customer PII, recipient IDs, tokens, URLs containing session credentials or API keys in logs, docs, issues or chat.
- No fabricated fills, OI aggressor, traded volume, probability, confidence or source freshness.
- No strategy/model promotion based only on a single backtest or in-sample results.

## Completion reporting

Report progress by phase and by release gate, not by number of features merged. A phase is complete only when its exit gate is evidenced in CI and, where applicable, a live read-only/controlled production check. Mark operational dependencies as **BLOCKED — OWNER INPUT REQUIRED**, not complete.


## Engineering workflow standard

Repository engineering tasks follow [Agentic Engineering Workflow](agentic_engineering_workflow.md). Durable engineering facts, decisions, incidents and prioritized tasks are maintained under [docs/engineering](engineering/NOTES.md). The default is one Orchestrator, one scoped Worker and one read-only Advisor; headless factory tasks remain non-production and require human PR review.
