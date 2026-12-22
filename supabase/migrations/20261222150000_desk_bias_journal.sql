-- Directional calls made by the customer note, graded by later M15 bars.
create table if not exists public.desk_bias_journal (
  as_of timestamptz primary key,
  side text not null check (side in ('UP', 'DOWN')),
  price numeric not null,
  target numeric,
  invalidation numeric,
  score numeric,
  outcome text,
  created_at timestamptz not null default now()
);

-- Server-side only: RLS on with no policies blocks anon and authenticated roles.
alter table public.desk_bias_journal enable row level security;
