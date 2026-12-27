-- Research OHLCV ledger used for source/instrument provenance and event outcomes.
-- Deliberately distinct from public.market_ohlcv, which is the basis/closed-bar
-- warehouse used by plan lifecycle and forward paper execution.
create table if not exists public.market_bars (
    source text not null,
    instrument text not null,
    timeframe text not null
        check (timeframe in ('m1', 'm5', 'm15', 'm30', 'h1', 'h4', 'd1')),
    bar_time timestamptz not null,
    open double precision not null,
    high double precision not null,
    low double precision not null,
    close double precision not null,
    volume double precision,
    is_final boolean not null default false,
    timezone text not null default 'UTC',
    provenance jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    primary key (source, instrument, timeframe, bar_time),
    check (open > 0 and high > 0 and low > 0 and close > 0),
    check (high >= low),
    check (volume is null or volume >= 0)
);

create index if not exists market_bars_history_lookup_idx
    on public.market_bars(source, instrument, timeframe, bar_time desc);

alter table public.market_bars enable row level security;
revoke all on table public.market_bars from anon, authenticated;
grant select, insert, update, delete on table public.market_bars to service_role;

comment on table public.market_bars is
    'Research OHLCV series with source/instrument/timeframe provenance; distinct from market_ohlcv lifecycle warehouse.';
