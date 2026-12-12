-- Deterministic Execution Authority Lock: versioned live narrative telemetry.
-- The existing public.llm_analysis_runs table is the production telemetry ledger.
alter table public.llm_analysis_runs
  add column if not exists schema_version text,
  add column if not exists narrative_source text not null default 'llm',
  add column if not exists fallback_reason text;

alter table public.llm_analysis_runs
  drop constraint if exists llm_analysis_runs_narrative_source_chk;
alter table public.llm_analysis_runs
  add constraint llm_analysis_runs_narrative_source_chk
  check (narrative_source in ('llm', 'deterministic_fallback'));

create index if not exists llm_analysis_runs_source_created_idx
  on public.llm_analysis_runs (narrative_source, created_at desc);

alter table public.llm_analysis_runs enable row level security;
revoke all on table public.llm_analysis_runs from anon, authenticated;
grant select, insert, update on table public.llm_analysis_runs to service_role;

drop policy if exists llm_analysis_runs_service_role
  on public.llm_analysis_runs;
create policy llm_analysis_runs_service_role
  on public.llm_analysis_runs
  for all to service_role
  using (true)
  with check (true);
