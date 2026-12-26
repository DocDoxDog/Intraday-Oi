# 05 — Data Dictionary and Logical ERD

**Status:** Logical target model. Names are proposed unless explicitly marked as existing in repository migrations/code.

## 1. Identifier conventions

- Use UUID primary keys for business entities.
- Use provider event IDs for source-level deduplication.
- Use stable canonical instrument IDs rather than provider symbol strings.
- Keep provider symbols in a mapping table with validity dates.
- Store all timestamps as timestamptz in UTC.
- Store the original provider timestamp and timezone/offset when supplied.
- Use event keys for idempotency; do not use only a rounded timestamp.
- Keep plan_id stable across plan versions.
- Keep broker account identifiers as aliases in all analytics and customer outputs.

## 2. Existing repository concepts

The repository includes migrations or code paths for the following entities. Presence in the repository does not prove presence in the live Supabase project.

| Entity | Repository evidence | Current live status |
|---|---|---|
| options_flow_snapshots | README and supabase_client.py | Not found in live public schema audit |
| market_bars | supabase_client.py upsert path and PR #223 preflight | Not found in live public schema audit |
| market_ohlcv | 019_ohlcv_warehouse.sql | Not found in live public schema audit |
| oi_exposure_snapshots / oi_flow_events / oi_migration_events | PR #223 preflight | Not found in live public schema audit |
| option_expirations / option_strike_observations | PR #223 preflight and multi-expiry code | Not found in live public schema audit |
| market_news / news_announcements | 020_market_news.sql and code | Not found in live public schema audit |
| trade_plan_journal | lifecycle and journal code/migrations | Not found in live public schema audit |
| trade_plan_events | 20261221010000 lifecycle migration | Not found in live public schema audit |
| trade_plan_delivery_receipts | lifecycle migration | Not found in live public schema audit |
| delivery_outbox | 20261215160000 migration and delivery_outbox.py | Not found in live public schema audit |
| signal_plan_ledger | journal code and migration set | Not found in live public schema audit |
| gold_market_economics_observations | WGC migration and code | Not found in live public schema audit |
| trade_plan_paper_execution_runs | paper execution migration | Not found in live public schema audit |
| quant_forecast_scores | 20261222130000 migration | Found; zero rows |
| quant_trade_reviews | 20261222130000 migration | Found; zero rows |
| market_news_revisions | 20261222130000 migration | Found; zero rows |
| market_news_reactions | 20261222130000 migration | Found; zero rows |
| trade_execution_events | PR #230 migration | Not found in live public schema audit |
| trade_execution_orders | PR #230 migration | Not found in live public schema audit |
| trade_execution_positions | PR #230 migration | Not found in live public schema audit |

## 3. Proposed core columns

### source_observations

| Column | Type | Meaning |
|---|---|---|
| observation_id | uuid | Internal immutable ID |
| source_id | uuid | Provider/source registry reference |
| provider_event_key | text | Provider-level event identity if available |
| source_as_of_at | timestamptz | Time the provider says the data represents |
| received_at | timestamptz | Collector receive time |
| normalized_at | timestamptz | Normalization completion time |
| payload_hash | text | SHA-256 or equivalent integrity digest |
| payload_schema_version | text | Raw payload contract version |
| object_path | text | Private Storage pointer for large raw payload |
| parse_status | text | PARSED / PARTIAL / REJECTED |
| quality_flags | jsonb | Explicit source/parse quality flags |

### market_bars

| Column | Type | Meaning |
|---|---|---|
| instrument_id | uuid | Canonical instrument |
| source_id | uuid | Provider identity |
| timeframe | text | M1/M5/M15/M30/H1/H4/D1 |
| bar_open_at | timestamptz | Bar start |
| bar_close_at | timestamptz | Bar end |
| open/high/low/close | numeric | OHLC values |
| volume | numeric nullable | Provider volume only when actually supplied |
| is_final | boolean | Whether the bar interval has closed |
| revision | integer | Correction/revision number |
| received_at | timestamptz | Collector receive time |
| quality_status | text | LIVE / STALE / PARTIAL / INVALID |

### options_chain_snapshots

| Column | Type | Meaning |
|---|---|---|
| snapshot_id | uuid | Snapshot identity |
| instrument_id | uuid | Underlying instrument |
| source_id | uuid | Options data provider |
| contract_root | text | Provider contract root |
| expiry | date | Contract expiry |
| trade_date | date nullable | Source trade date |
| source_as_of_at | timestamptz nullable | Provider timestamp |
| captured_at | timestamptz | Collector time |
| underlying_price | numeric | Price used for calculations |
| basis_id | uuid nullable | Spot/futures/CFD mapping |
| row_count | integer | Number of strike rows |
| coverage | jsonb | Field coverage and sufficiency |
| quality_status | text | LIVE / STALE / PARTIAL / UNKNOWN |

### option_strike_observations

| Column | Type | Meaning |
|---|---|---|
| snapshot_id | uuid | Parent snapshot |
| strike | numeric | Strike |
| option_type | text | CALL / PUT |
| open_interest | numeric nullable | OI stock |
| volume | numeric nullable | Only if source reports true volume |
| implied_volatility | numeric nullable | IV |
| delta/gamma/vega/theta | numeric nullable | Greek values |
| bid/ask/last | numeric nullable | Quote fields if supplied |
| source_fields | jsonb | Original normalized source fields |

### market_feature_snapshots

| Column | Type | Meaning |
|---|---|---|
| feature_snapshot_id | uuid | Immutable feature snapshot |
| instrument_id | uuid | Canonical instrument |
| as_of_at | timestamptz | Decision observation time |
| feature_version | text | Feature schema/calculation version |
| source_observation_ids | uuid[] / relation | Exact source evidence |
| basis_id | uuid nullable | Price-basis version |
| quality_status | text | Aggregate quality |
| feature_payload | jsonb | Compact derived features |
| code_sha | text | Code revision |

### decision_runs

| Column | Type | Meaning |
|---|---|---|
| decision_id | uuid | Decision identity |
| feature_snapshot_id | uuid | Feature snapshot used |
| decision_version | text | Rules/model version |
| action | text | BUY / SELL / WAIT / NO_TRADE |
| bias | text | Bullish / bearish / neutral / range |
| confidence | numeric nullable | Score with explicit semantics |
| confidence_type | text | Score / calibrated probability / rank |
| thesis | text | Primary interpretation |
| counter_thesis | text | Competing evidence |
| invalidation | jsonb | Conditions that invalidate the view |
| created_at | timestamptz | Decision time |

### trade_plans and trade_plan_versions

A plan is a stable identity. Each material change creates a new version. Do not overwrite the prior Entry, Stop, Targets, route or expiry without an auditable version.

### trade_plan_events

Append-only event stream. Suggested event types include:
- PLAN_CREATED
- PLAN_PUBLISHED
- PLAN_UPDATED
- PLAN_TRIGGERED
- PLAN_INVALIDATED
- PLAN_EXPIRED
- PAPER_ENTRY_TOUCHED
- PAPER_TP_TOUCHED
- PAPER_SL_TOUCHED
- BROKER_ORDER_SUBMITTED
- BROKER_ORDER_ACCEPTED
- BROKER_DEAL_FILL
- BROKER_PARTIAL_CLOSE
- BROKER_POSITION_CLOSED
- RECONCILIATION_REQUIRED

Event payload must include event key, occurred_at, received_at, evidence source and schema version.

### trade_execution_events / orders / positions

PR #230 already proposes these three entities. Keep them distinct:
- Event table is append-only evidence.
- Order table is a rebuildable order projection.
- Position table is a rebuildable position projection.

Do not use position snapshots to invent a first-fill time. If only a snapshot exists, set fill_time_status to POSITION_SNAPSHOT_ONLY.

## 4. Logical ERD

~~~mermaid
erDiagram
  DATA_SOURCES ||--o{ INGESTION_RUNS : runs
  DATA_SOURCES ||--o{ SOURCE_OBSERVATIONS : emits
  INGESTION_RUNS ||--o{ SOURCE_OBSERVATIONS : receives
  INSTRUMENTS ||--o{ MARKET_BARS : has
  DATA_SOURCES ||--o{ MARKET_BARS : supplies
  INSTRUMENTS ||--o{ OPTIONS_CHAIN_SNAPSHOTS : underlies
  OPTIONS_CHAIN_SNAPSHOTS ||--o{ OPTION_STRIKE_OBSERVATIONS : contains
  SOURCE_OBSERVATIONS ||--o{ MARKET_FEATURE_SNAPSHOTS : supports
  INSTRUMENTS ||--o{ MARKET_FEATURE_SNAPSHOTS : features
  MARKET_FEATURE_SNAPSHOTS ||--o{ DECISION_RUNS : feeds
  DECISION_RUNS ||--o{ DECISION_EVIDENCE : explains
  DECISION_RUNS ||--o{ TRADE_PLANS : proposes
  TRADE_PLANS ||--o{ TRADE_PLAN_VERSIONS : versions
  TRADE_PLANS ||--o{ TRADE_PLAN_EVENTS : transitions
  TRADE_PLANS ||--o{ PAPER_EXECUTION_EVENTS : simulates
  TRADE_PLANS ||--o{ TRADE_EXECUTION_EVENTS : links
  TRADE_EXECUTION_EVENTS ||--o{ TRADE_EXECUTION_ORDERS : projects
  TRADE_EXECUTION_EVENTS ||--o{ TRADE_EXECUTION_POSITIONS : projects
  TRADE_PLANS ||--o{ QUANT_FORECAST_SCORES : evaluates
  TRADE_PLANS ||--o{ QUANT_TRADE_REVIEWS : reviews
  TRADE_PLAN_EVENTS ||--o{ DELIVERY_OUTBOX : notifies
  DELIVERY_OUTBOX ||--o{ DELIVERY_ATTEMPTS : attempts
~~~

The ERD is logical. The physical design must decide whether source observations are linked through a bridge table rather than an array, and how partition keys affect unique constraints.

## 5. Important naming decisions for PM

1. Resolve market_bars versus market_ohlcv.
2. Resolve whether options_flow_snapshots is the canonical snapshot header or a legacy compatibility table.
3. Standardize instrument identifiers and price-basis identifiers.
4. Standardize plan identity and version tables around the existing trade_plan_journal.
5. Standardize the broker event schema with the PR #230 migration.
6. Standardize event time, source as-of time, received time and normalized time across all domains.
7. Decide if research tables remain in public or move behind secure views.

## 6. Physical design cautions

- Partitioned table primary/unique keys must include the partition key.
- Do not assume a unique provider event key can be globally enforced by a partitioned table unless the key includes the partition column or a separate deduplication registry is used.
- Index for common queries: instrument + timeframe + bar time; source + as-of time; plan + event time; broker/account/position + event time.
- Keep JSONB for flexible evidence, not as a substitute for typed query columns.
- Use numeric for price/volume fields where exact decimal semantics matter; define units and precision.
- Add foreign keys where lifecycle and retention requirements permit.
- Avoid a broad cascade-delete design for immutable research evidence.
