-- Persistent OHLCV warehouse for XAUUSD/GC M5/M15/H1/H4.
create table if not exists public.market_ohlcv (
    symbol text not null,
    timeframe text not null check (timeframe in ('m5','m15','h1','h4')),
    ts_utc timestamptz not null,
    open double precision not null,
    high double precision not null,
    low double precision not null,
    close double precision not null,
    volume double precision,
    basis double precision,
    is_closed boolean not null default true,
    updated_at timestamptz not null default now(),
    primary key (symbol, timeframe, ts_utc),
    check (high >= low),
    check (open > 0 and high > 0 and low > 0 and close > 0)
);

create index if not exists market_ohlcv_lookup_idx
    on public.market_ohlcv(symbol, timeframe, ts_utc desc);

create index if not exists market_ohlcv_ts_idx
    on public.market_ohlcv(ts_utc desc);

alter table public.market_ohlcv enable row level security;
revoke all on table public.market_ohlcv from anon, authenticated;
grant select, insert, update, delete on table public.market_ohlcv to service_role;
