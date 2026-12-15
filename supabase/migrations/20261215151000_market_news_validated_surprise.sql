-- Store neutral, source-validated Actual-versus-Forecast comparisons separately
-- from the observed post-release price reaction (m15_range_pts).

alter table public.market_news
  add column if not exists actual_source text,
  add column if not exists forecast_source text,
  add column if not exists surprise_status text not null default 'UNAVAILABLE',
  add column if not exists surprise_value numeric,
  add column if not exists surprise_unit text,
  add column if not exists surprise_direction text;

alter table public.market_news
  drop constraint if exists market_news_surprise_value_finite_chk;

alter table public.market_news
  add constraint market_news_surprise_value_finite_chk
  check (
    surprise_value is null
    or (surprise_value > '-Infinity'::numeric and surprise_value < 'Infinity'::numeric)
  );

comment on column public.market_news.surprise_status is
  'VALIDATED only when actual and forecast have explicit source provenance and matching units; otherwise a suppression reason.';
comment on column public.market_news.surprise_value is
  'Neutral numeric Actual minus Forecast; no bullish/bearish interpretation is implied.';
comment on column public.market_news.surprise_direction is
  'ABOVE, BELOW or IN_LINE; distinct from gold price reaction.';
comment on column public.market_news.m15_range_pts is
  'Observed first-15-minute XAUUSD range after release; not a directional return.';
