-- Delivery observability for per-recipient success/failure auditing.
alter table public.delivery_events
  add column if not exists status text not null default 'SENT',
  add column if not exists message_count integer not null default 0,
  add column if not exists error text;

comment on column public.delivery_events.status is 'SENT, PARTIAL or FAILED; delivery telemetry only';
comment on column public.delivery_events.message_count is 'Number of successfully submitted messages for this delivery event';
comment on column public.delivery_events.error is 'Best-effort failure detail; never contains credentials';
