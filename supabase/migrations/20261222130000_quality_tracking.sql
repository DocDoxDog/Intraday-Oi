-- Additive tables for calibration, post-mortem and point-in-time news history.
-- Server-only: RLS on, no anon/authenticated access. No foreign keys, so this
-- can be applied before or after the legacy backup restore.
create table if not exists public.quant_forecast_scores (
  id uuid primary key default gen_random_uuid(),
  plan_id uuid not null,
  model_version text not null,
  probability numeric not null check (probability >= 0 and probability <= 1),
  forecast_at timestamptz not null default now(),
  outcome smallint check (outcome in (0, 1)),
  resolved_at timestamptz,
  unique (plan_id, model_version)
);

create table if not exists public.quant_trade_reviews (
  plan_id uuid primary key,
  failure_type text not null check (failure_type in (
    'DIRECTION_WRONG','EARLY_SL_THEN_HIT_TP','REGIME_SHIFT_MID_TRADE','NEWS_SHOCK_OVERRUN',
    'SQUEEZE_UNDERESTIMATED','CHOP_OVERTRADED','DATA_OR_BASIS_ARTIFACT')),
  gross_r numeric,
  net_r numeric,
  bar_coverage_pct numeric check (bar_coverage_pct between 0 and 100),
  reviewed_at timestamptz not null default now()
);

create table if not exists public.market_news_revisions (
  id bigint generated always as identity primary key,
  event_key text not null,
  actual numeric,
  forecast numeric,
  previous numeric,
  revised_previous numeric,
  unit text,
  source text not null,
  recorded_at timestamptz not null default now()
);
create index if not exists market_news_revisions_key_idx
  on public.market_news_revisions (event_key, recorded_at desc);

create table if not exists public.market_news_reactions (
  event_key text not null,
  horizon_minutes integer not null check (horizon_minutes > 0),
  xau_change numeric,
  dxy_change numeric,
  real_yield_change numeric,
  measured_at timestamptz not null default now(),
  primary key (event_key, horizon_minutes)
);

alter table public.quant_forecast_scores enable row level security;
alter table public.quant_trade_reviews enable row level security;
alter table public.market_news_revisions enable row level security;
alter table public.market_news_reactions enable row level security;
revoke all on public.quant_forecast_scores, public.quant_trade_reviews,
  public.market_news_revisions, public.market_news_reactions from anon, authenticated;
grant select, insert, update on public.quant_forecast_scores, public.quant_trade_reviews,
  public.market_news_reactions to service_role;
-- Revisions are append-only.
revoke all on public.market_news_revisions from service_role;
grant select, insert on public.market_news_revisions to service_role;
