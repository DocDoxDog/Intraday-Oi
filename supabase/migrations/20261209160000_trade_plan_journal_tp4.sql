alter table public.trade_plan_journal
add column if not exists tp4_hit_at timestamptz;
