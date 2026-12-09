-- Persistent market-news warehouse and cross-run alert-stage idempotency.
create table if not exists public.market_news (
    news_uid text primary key,
    source text not null,
    currency text,
    impact text,
    title text not null,
    summary text,
    scheduled_at_utc timestamptz,
    published_at_utc timestamptz,
    forecast text,
    previous text,
    actual text,
    alert_stage text check (
        alert_stage is null
        or alert_stage in ('NEW', 'PRE_30M', 'ACTUAL_RELEASED', 'BREAKING_SENT')
    ),
    m15_range_pts double precision,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists market_news_published_idx
    on public.market_news(published_at_utc desc);

create index if not exists market_news_scheduled_idx
    on public.market_news(scheduled_at_utc desc);

create index if not exists market_news_stage_idx
    on public.market_news(alert_stage, scheduled_at_utc desc);

alter table public.market_news enable row level security;

revoke all on table public.market_news from anon, authenticated;
grant select, insert, update, delete on table public.market_news to service_role;

create or replace function public.claim_market_news_stage(
    p_news_uid text,
    p_stage text
)
returns boolean
language plpgsql
security invoker
as $$
declare
    changed integer;
begin
    if p_stage not in ('NEW', 'PRE_30M', 'ACTUAL_RELEASED', 'BREAKING_SENT') then
        raise exception 'INVALID_MARKET_NEWS_STAGE';
    end if;

    update public.market_news
       set alert_stage = p_stage,
           updated_at = now()
     where news_uid = p_news_uid
       and (
            (p_stage = 'NEW'
             and alert_stage is null)
         or (p_stage = 'PRE_30M'
             and (alert_stage is null or alert_stage = 'NEW'))
         or (p_stage = 'ACTUAL_RELEASED'
             and (alert_stage is null or alert_stage in ('NEW', 'PRE_30M')))
         or (p_stage = 'BREAKING_SENT'
             and alert_stage is distinct from 'BREAKING_SENT')
       );

    get diagnostics changed = row_count;
    return changed = 1;
end;
$$;

revoke execute on function public.claim_market_news_stage(text, text)
    from public, anon, authenticated;

grant execute on function public.claim_market_news_stage(text, text)
    to service_role;
