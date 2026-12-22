alter table public.market_news_revisions add column if not exists event_time timestamptz;
create index if not exists market_news_revisions_event_time_idx
  on public.market_news_revisions (event_time desc);
