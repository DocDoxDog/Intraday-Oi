# Intraday-Oi — Product Manager Handover Package

**Prepared:** 2026-12-26 (Asia/Bangkok)  
**Repository:** https://github.com/DocDoxDog/Intraday-Oi  
**Documentation branch:** docs/pm-handover-supabase-analytics-20261226  
**Purpose:** Product, data-platform and engineering handover for the next design cycle.

## Why this package exists

Intraday-Oi has evolved beyond a scraper that publishes an OI report. The target product is an evidence-driven XAUUSD market-intelligence and trade-research system that connects:

1. Market-data acquisition and source-health monitoring.
2. Price-path, OHLC, options positioning, gamma, volatility and macro context.
3. Deterministic decision gates and a governed analyst narrative.
4. Persistent trade-plan identity and lifecycle tracking.
5. Paper-path outcomes kept separate from broker-confirmed execution.
6. Customer delivery and operational audit.
7. Point-in-time research, model evaluation and strategy feedback.

This package gives a Product Manager a single starting point: what exists in code, what is only present on an open branch, what the connected Supabase project actually contains, what is missing, and what should be built next.

## Read in this order

| Order | Document | Main question |
|---|---|---|
| 1 | 01_PRODUCT_AND_SYSTEM_INVENTORY.md | What does the system do today, and what are its boundaries? |
| 2 | 02_SUPABASE_ANALYTICS_DATA_PLATFORM.md | How should Supabase evolve into a trustworthy analytical data platform? |
| 3 | 03_ANALYTICS_METRICS_AND_RESEARCH.md | What should we measure, learn and validate? |
| 4 | 04_ROADMAP_ACCEPTANCE_RISKS.md | What should be built first, and how do we know it is done? |
| 5 | 05_DATA_DICTIONARY_AND_ERD.md | What are the core entities, facts and relationships? |
| 6 | 06_EVIDENCE_AND_OPEN_WORK_REGISTER.md | Which statements are verified, which PRs are open, and what remains uncertain? |

## Evidence labels used throughout

- **LIVE-VERIFIED** — observed directly in the connected Supabase project or current GitHub state during this audit.
- **REPO-VERIFIED** — present in the repository branch inspected, but not proof of production deployment.
- **OPEN-PR** — implementation exists on an unmerged pull request.
- **PROPOSED** — recommended target design, not implemented.
- **UNKNOWN / NEEDS-VALIDATION** — evidence is insufficient; PM/engineering must verify before committing scope.

Do not convert OPEN-PR or PROPOSED items into claims about production capability.

## Executive conclusion

The largest near-term risk is not a lack of analytical features. It is persistence and provenance integrity. The repository contains a substantial data and analysis pipeline, while the connected Supabase project currently exposes only four public tables and records two applied migrations. Those four tables currently contain zero rows. The repository contains a much larger migration history and code paths that reference many more tables. This is a schema/migration drift problem that must be reconciled before adding a large new analytics schema.

The second priority is security: Supabase Advisor currently reports that the public SECURITY DEFINER event-trigger function rls_auto_enable() is executable by anon and authenticated roles. A proposed fix exists in open Draft PR #225 but has not been merged or verified against the connected database.

The third priority is to complete the current market/execution branch. PR #230 is a Draft stacked on the LINE delivery branch. Its latest inspected CI run failed four tests. It is not ready to merge or deploy.

## Non-goals and safety boundaries

This package is design and handover material. It does not authorize or perform:
- Applying migrations to the live Supabase project.
- Enabling extensions or scheduled database jobs.
- Changing GitHub Actions or external scheduler production settings.
- Connecting a live broker account.
- Placing, modifying or cancelling broker orders.
- Changing customer recipients, channel permissions or message delivery.
- Exposing service-role credentials or broker credentials.
- Deleting or rewriting existing market history.

All database design work should begin in a disposable/staging environment after migration reconciliation and backup verification.

## Current product recommendation

Treat Supabase as the system of record for market observations, analytical snapshots, plans, events, execution evidence and delivery audit. Do not treat it as an unbounded dump of every raw payload or every intermediate LLM token.

Use a layered architecture:
- Immutable source/ingestion evidence.
- Normalized market facts.
- Versioned analytical features and decisions.
- Append-only plan/execution/delivery events.
- Rebuildable current-state projections.
- Research outcomes and aggregate metrics.

Keep raw payload archives and large chart artifacts in private object storage where licensing permits. Keep queryable normalized facts and compact provenance in Postgres. Use native PostgreSQL partitioning for high-volume time series. Do not assume TimescaleDB is available on this Supabase Postgres 17 project.

## Handover owner checklist

Before PM signs off the next roadmap:
- [ ] Reconcile repository migrations against the live Supabase schema and migration ledger.
- [ ] Resolve the public SECURITY DEFINER function finding.
- [ ] Verify which persistence tables the live runtime can actually read and write.
- [ ] Decide the minimum historical data required for research, licensing and retention.
- [ ] Define source timestamp, ingestion timestamp and point-in-time rules.
- [ ] Agree the canonical identifiers linking observation → feature snapshot → decision → plan → execution → delivery.
- [ ] Define the read-only broker adapter and demo-account acceptance criteria.
- [ ] Decide whether a PM dashboard is internal-only or multi-tenant/customer-facing.
- [ ] Approve a staged migration plan; do not apply the design SQL directly to production.
