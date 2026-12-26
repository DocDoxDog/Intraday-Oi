-- DESIGN REFERENCE ONLY — NOT A MIGRATION.
-- Do not apply this file to Production.
-- PM / DB owner must reconcile this logical model against the live schema,
-- repository migrations, current application contracts, provider licensing,
-- partition policy, RLS grants and rollback requirements first.
--
-- Target: Supabase PostgreSQL 17.
-- Design preference: native PostgreSQL declarative partitioning.
-- TimescaleDB must not be assumed available on this Supabase Postgres 17 project.
--
-- This is a starter DDL for the new provenance / market-feature layer only.
-- It intentionally does not recreate legacy options_flow_snapshots,
-- trade_plan_journal, delivery_outbox or the PR #230 broker ledger.

create table if not exists public.data_sources (
    source_id uuid primary key default gen_random_uuid(),
    provider text not null,
    product text not null,
    source_name text not null,
    source_type text not null,
    expected_interval_seconds integer,
    max_age_seconds integer,
    decision_critical boolean not null default false,
    enabled boolean not null default true,
    entitlement_reference text,
    terms_reference text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (provider, product, source_name)
);

create table if not exists public.ingestion_runs (
    run_id uuid primary key default gen_random_uuid(),
    source_id uuid not null references public.data_sources(source_id),
    run_mode text not null,
    started_at timestamptz not null,
    finished_at timestamptz,
    status text not null check (status in (
        'RUNNING','SUCCEEDED','PARTIAL','FAILED','CANCELLED'
    )),
    records_seen integer not null default 0 check (records_seen >= 0),
    records_accepted integer not null default 0 check (records_accepted >= 0),
    records_rejected integer not null default 0 check (records_rejected >= 0),
    error_code text,
    error_detail text,
    code_sha text,
    collector_version text,
    created_at timestamptz not null default now()
);

-- Raw observation metadata. Large payloads should normally be stored in a
-- private object-storage bucket; Postgres stores a hash and object pointer.
-- This table is initially unpartitioned. Partition only after measuring volume.
create table if not exists public.source_observations (
    observation_id uuid primary key default gen_random_uuid(),
    run_id uuid not null references public.ingestion_runs(run_id),
    source_id uuid not null references public.data_sources(source_id),
    provider_event_key text,
    source_as_of_at timestamptz,
    published_at timestamptz,
    event_at timestamptz,
    received_at timestamptz not null default now(),
    normalized_at timestamptz,
    payload_hash text not null,
    payload_schema_version text not null,
    object_bucket text,
    object_path text,
    parse_status text not null check (parse_status in (
        'PARSED','PARTIAL','REJECTED','NOT_REQUIRED'
    )),
    quality_status text not null check (quality_status in (
        'LIVE','STALE','MISSING','PARTIAL','INVALID','UNKNOWN'
    )),
    quality_flags jsonb not null default '[]'::jsonb,
    normalized_metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists source_observations_source_asof_idx
    on public.source_observations(source_id, source_as_of_at desc);
create index if not exists source_observations_received_idx
    on public.source_observations(received_at desc);
create index if not exists source_observations_run_idx
    on public.source_observations(run_id);

-- A separate global idempotency registry avoids relying on a unique constraint
-- that cannot span arbitrary time partitions. Provider keys must be stable.
create table if not exists public.source_event_dedup (
    source_id uuid not null references public.data_sources(source_id),
    provider_event_key text not null,
    first_observation_id uuid not null references public.source_observations(observation_id),
    first_seen_at timestamptz not null default now(),
    primary key (source_id, provider_event_key)
);

-- Canonical OHLC table. The partition key (bar_time) is part of the primary
-- key as required by PostgreSQL partitioned-table uniqueness rules.
-- Create time-range partitions before inserting data.
create table if not exists public.market_bars (
    source text not null,
    instrument text not null,
    timeframe text not null check (timeframe in (
        'm1','m5','m15','m30','h1','h4','d1'
    )),
    bar_time timestamptz not null,
    bar_close_time timestamptz,
    open numeric(20,8) not null,
    high numeric(20,8) not null,
    low numeric(20,8) not null,
    close numeric(20,8) not null,
    volume numeric(24,8),
    is_final boolean not null default false,
    revision integer not null default 1 check (revision > 0),
    received_at timestamptz not null default now(),
    quality_status text not null default 'UNKNOWN',
    provenance jsonb not null default '{}'::jsonb,
    primary key (source, instrument, timeframe, bar_time),
    check (high >= low),
    check (high >= greatest(open, close)),
    check (low <= least(open, close)),
    check (volume is null or volume >= 0)
) partition by range (bar_time);

create index if not exists market_bars_instrument_tf_time_idx
    on public.market_bars(instrument, timeframe, bar_time desc);
create index if not exists market_bars_source_time_idx
    on public.market_bars(source, bar_time desc);

create table if not exists public.market_basis_observations (
    basis_id uuid primary key default gen_random_uuid(),
    instrument text not null,
    spot_source text not null,
    futures_source text not null,
    spot_as_of_at timestamptz not null,
    futures_as_of_at timestamptz not null,
    captured_at timestamptz not null default now(),
    spot_price numeric(20,8) not null,
    futures_price numeric(20,8) not null,
    basis_value numeric(20,8) not null,
    conversion_version text not null,
    quality_status text not null,
    quality_flags jsonb not null default '[]'::jsonb
);

create index if not exists market_basis_instrument_time_idx
    on public.market_basis_observations(instrument, captured_at desc);

create table if not exists public.options_chain_snapshots (
    snapshot_id uuid primary key default gen_random_uuid(),
    instrument text not null,
    source_id uuid not null references public.data_sources(source_id),
    contract_root text not null,
    expiry date not null,
    trade_date date,
    source_as_of_at timestamptz,
    captured_at timestamptz not null default now(),
    underlying_price numeric(20,8),
    basis_id uuid references public.market_basis_observations(basis_id),
    row_count integer not null default 0 check (row_count >= 0),
    coverage jsonb not null default '{}'::jsonb,
    quality_status text not null,
    source_payload_hash text,
    calculation_version text
);

create index if not exists options_chain_instrument_expiry_time_idx
    on public.options_chain_snapshots(instrument, expiry, captured_at desc);
create index if not exists options_chain_source_asof_idx
    on public.options_chain_snapshots(source_id, source_as_of_at desc);

-- Strike-level table can become high-volume. The partition key is snapshot_at.
-- Include snapshot_at in the primary key. Create partitions before ingestion.
create table if not exists public.option_strike_observations (
    snapshot_at timestamptz not null,
    snapshot_id uuid not null references public.options_chain_snapshots(snapshot_id),
    strike numeric(20,8) not null,
    option_type text not null check (option_type in ('CALL','PUT')),
    open_interest numeric(24,8),
    volume numeric(24,8),
    implied_volatility numeric(20,10),
    delta numeric(20,10),
    gamma numeric(24,14),
    vega numeric(24,14),
    theta numeric(24,14),
    bid numeric(20,8),
    ask numeric(20,8),
    last_price numeric(20,8),
    source_fields jsonb not null default '{}'::jsonb,
    quality_flags jsonb not null default '[]'::jsonb,
    primary key (snapshot_at, snapshot_id, strike, option_type),
    check (open_interest is null or open_interest >= 0),
    check (volume is null or volume >= 0)
) partition by range (snapshot_at);

create index if not exists option_strikes_snapshot_strike_idx
    on public.option_strike_observations(snapshot_id, strike);
create index if not exists option_strikes_type_oi_idx
    on public.option_strike_observations(snapshot_id, option_type, open_interest desc);

create table if not exists public.market_feature_snapshots (
    feature_snapshot_id uuid primary key default gen_random_uuid(),
    instrument text not null,
    as_of_at timestamptz not null,
    feature_version text not null,
    code_sha text,
    source_observation_ids uuid[] not null default '{}'::uuid[],
    options_snapshot_id uuid references public.options_chain_snapshots(snapshot_id),
    basis_id uuid references public.market_basis_observations(basis_id),
    source_quality jsonb not null default '{}'::jsonb,
    feature_payload jsonb not null,
    created_at timestamptz not null default now(),
    unique (instrument, as_of_at, feature_version)
);

create index if not exists market_feature_instrument_time_idx
    on public.market_feature_snapshots(instrument, as_of_at desc);

create table if not exists public.price_journey_windows (
    journey_id uuid primary key default gen_random_uuid(),
    feature_snapshot_id uuid not null references public.market_feature_snapshots(feature_snapshot_id),
    window_code text not null check (window_code in ('1m','5m','15m','1h')),
    start_at timestamptz,
    end_at timestamptz,
    bar_count integer not null default 0,
    expected_bar_count integer,
    coverage_pct numeric(6,3),
    path_status text not null check (path_status in (
        'LIVE','STALE','NO_DATA','GAPPED','UNKNOWN','PARTIAL'
    )),
    start_price numeric(20,8),
    end_price numeric(20,8),
    high_price numeric(20,8),
    low_price numeric(20,8),
    return_value numeric(20,10),
    range_value numeric(20,8),
    path_metrics jsonb not null default '{}'::jsonb,
    calculation_version text not null,
    unique (feature_snapshot_id, window_code)
);

create table if not exists public.wall_interaction_events (
    wall_event_id uuid primary key default gen_random_uuid(),
    feature_snapshot_id uuid not null references public.market_feature_snapshots(feature_snapshot_id),
    options_snapshot_id uuid references public.options_chain_snapshots(snapshot_id),
    instrument text not null,
    wall_type text not null check (wall_type in ('CALL_WALL','PUT_WALL','GAMMA_FLIP','OTHER')),
    price_basis text not null,
    level numeric(20,8) not null,
    first_touch_at timestamptz,
    reaction text not null check (reaction in (
        'TOUCH','WICK_THROUGH','CLOSE_THROUGH','REJECT_UP','REJECT_DOWN',
        'ACCEPT_ABOVE','ACCEPT_BELOW','UNKNOWN'
    )),
    evidence jsonb not null default '{}'::jsonb,
    outcome_horizons jsonb not null default '{}'::jsonb,
    hypothesis text,
    hypothesis_confidence numeric(6,5),
    quality_flags jsonb not null default '[]'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists wall_interactions_instrument_time_idx
    on public.wall_interaction_events(instrument, first_touch_at desc);
create index if not exists wall_interactions_feature_idx
    on public.wall_interaction_events(feature_snapshot_id);

create table if not exists public.decision_runs (
    decision_id uuid primary key default gen_random_uuid(),
    feature_snapshot_id uuid not null references public.market_feature_snapshots(feature_snapshot_id),
    decision_version text not null,
    action text not null check (action in ('BUY','SELL','WAIT','NO_TRADE')),
    bias text,
    confidence numeric(8,6),
    confidence_type text not null default 'UNVALIDATED_SCORE',
    thesis text,
    counter_thesis text,
    invalidation jsonb not null default '{}'::jsonb,
    decision_payload jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists decision_runs_feature_time_idx
    on public.decision_runs(feature_snapshot_id, created_at desc);

create table if not exists public.decision_evidence (
    evidence_id uuid primary key default gen_random_uuid(),
    decision_id uuid not null references public.decision_runs(decision_id),
    source_observation_id uuid references public.source_observations(observation_id),
    evidence_type text not null,
    direction text check (direction in ('BULLISH','BEARISH','NEUTRAL','MIXED','UNKNOWN')),
    evidence_role text not null check (evidence_role in ('SUPPORT','COUNTER','RISK','CONTEXT')),
    quality_status text not null,
    evidence_payload jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists decision_evidence_decision_idx
    on public.decision_evidence(decision_id, evidence_role);

-- Apply RLS to all public tables in the eventual migration.
-- Do not grant anon/authenticated access by default.
-- Service-role access is server-only and bypasses RLS.
alter table public.data_sources enable row level security;
alter table public.ingestion_runs enable row level security;
alter table public.source_observations enable row level security;
alter table public.source_event_dedup enable row level security;
alter table public.market_bars enable row level security;
alter table public.market_basis_observations enable row level security;
alter table public.options_chain_snapshots enable row level security;
alter table public.option_strike_observations enable row level security;
alter table public.market_feature_snapshots enable row level security;
alter table public.price_journey_windows enable row level security;
alter table public.wall_interaction_events enable row level security;
alter table public.decision_runs enable row level security;
alter table public.decision_evidence enable row level security;

revoke all on public.data_sources, public.ingestion_runs, public.source_observations,
    public.source_event_dedup, public.market_bars, public.market_basis_observations,
    public.options_chain_snapshots, public.option_strike_observations,
    public.market_feature_snapshots, public.price_journey_windows,
    public.wall_interaction_events, public.decision_runs, public.decision_evidence
from anon, authenticated;

grant select, insert, update on public.data_sources to service_role;
grant select, insert, update on public.ingestion_runs to service_role;
grant select, insert, update on public.source_observations to service_role;
grant select, insert on public.source_event_dedup to service_role;
grant select, insert, update on public.market_bars to service_role;
grant select, insert on public.market_basis_observations to service_role;
grant select, insert on public.options_chain_snapshots to service_role;
grant select, insert on public.option_strike_observations to service_role;
grant select, insert on public.market_feature_snapshots to service_role;
grant select, insert on public.price_journey_windows to service_role;
grant select, insert on public.wall_interaction_events to service_role;
grant select, insert on public.decision_runs to service_role;
grant select, insert on public.decision_evidence to service_role;

-- Before turning this into a real migration:
-- 1. Reconcile all existing tables and foreign keys.
-- 2. Decide whether market_bars or market_ohlcv is canonical.
-- 3. Create monthly partitions for every partitioned parent table.
-- 4. Validate the PostgREST schema exposure and service-role access path.
-- 5. Add RLS tests and negative permission tests.
-- 6. Add retention and archive policy only after data-volume and licensing review.
-- 7. Run on a disposable Supabase branch and compare schema / query plans.
