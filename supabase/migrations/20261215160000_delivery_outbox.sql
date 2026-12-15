-- Durable delivery outbox: claim before contacting a customer channel.
-- This is delivery coordination, not proof of broker execution or trade state.

create table if not exists public.delivery_outbox (
  id uuid primary key default gen_random_uuid(),
  channel text not null,
  recipient_id text not null,
  event_id text not null,
  phase text not null,
  payload_hash text not null,
  payload_metadata jsonb not null default '{}'::jsonb,
  status text not null default 'PENDING'
    check (status in ('PENDING', 'SENDING', 'PARTIAL', 'SENT', 'FAILED')),
  attempt_count integer not null default 0 check (attempt_count >= 0),
  message_count integer not null default 0 check (message_count >= 0),
  lease_owner text,
  lease_expires_at timestamptz,
  last_error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  sent_at timestamptz,
  constraint delivery_outbox_identity_uq
    unique (channel, recipient_id, event_id, phase)
);

create index if not exists delivery_outbox_state_lease_idx
  on public.delivery_outbox (status, lease_expires_at, updated_at desc);
create index if not exists delivery_outbox_event_idx
  on public.delivery_outbox (event_id, phase, channel);

alter table public.delivery_outbox enable row level security;
revoke all on table public.delivery_outbox from anon, authenticated, service_role;

create or replace function public.claim_delivery_outbox(
  p_channel text,
  p_recipient_id text,
  p_event_id text,
  p_phase text,
  p_payload_hash text,
  p_payload_metadata jsonb default '{}'::jsonb,
  p_lease_owner text default null,
  p_lease_seconds integer default 180
)
returns table (
  delivery_id uuid,
  claimed boolean,
  state text,
  attempts integer,
  stored_payload_hash text
)
language plpgsql
security definer
set search_path = public
as $$
declare
  v_row public.delivery_outbox%rowtype;
  v_owner text;
begin
  if coalesce(trim(p_channel), '') = ''
    or coalesce(trim(p_recipient_id), '') = ''
    or coalesce(trim(p_event_id), '') = ''
    or coalesce(trim(p_phase), '') = ''
    or coalesce(trim(p_payload_hash), '') = '' then
    raise exception 'DELIVERY_OUTBOX_INVALID_IDENTITY';
  end if;

  v_owner := coalesce(nullif(trim(p_lease_owner), ''), gen_random_uuid()::text);

  insert into public.delivery_outbox (
    channel, recipient_id, event_id, phase,
    payload_hash, payload_metadata, status
  )
  values (
    left(trim(p_channel), 32),
    left(trim(p_recipient_id), 256),
    left(trim(p_event_id), 256),
    left(trim(p_phase), 64),
    left(trim(p_payload_hash), 128),
    coalesce(p_payload_metadata, '{}'::jsonb),
    'PENDING'
  )
  on conflict (channel, recipient_id, event_id, phase) do nothing;

  select *
    into v_row
    from public.delivery_outbox
   where channel = left(trim(p_channel), 32)
     and recipient_id = left(trim(p_recipient_id), 256)
     and event_id = left(trim(p_event_id), 256)
     and phase = left(trim(p_phase), 64)
   for update;

  if v_row.payload_hash <> left(trim(p_payload_hash), 128) then
    return query select v_row.id, false, 'PAYLOAD_CONFLICT', v_row.attempt_count, v_row.payload_hash;
    return;
  end if;

  if v_row.status = 'SENT' then
    return query select v_row.id, false, 'SENT', v_row.attempt_count, v_row.payload_hash;
    return;
  end if;

  if v_row.status = 'SENDING'
    and v_row.lease_expires_at is not null
    and v_row.lease_expires_at > now() then
    return query select v_row.id, false, 'IN_PROGRESS', v_row.attempt_count, v_row.payload_hash;
    return;
  end if;

  update public.delivery_outbox
     set status = 'SENDING',
         attempt_count = attempt_count + 1,
         lease_owner = v_owner,
         lease_expires_at = now() + make_interval(secs => greatest(15, least(1800, coalesce(p_lease_seconds, 180)))),
         last_error = null,
         updated_at = now()
   where id = v_row.id
   returning * into v_row;

  return query select v_row.id, true, v_row.status, v_row.attempt_count, v_row.payload_hash;
end;
$$;

create or replace function public.complete_delivery_outbox(
  p_channel text,
  p_recipient_id text,
  p_event_id text,
  p_phase text,
  p_lease_owner text,
  p_message_count integer default 0
)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
declare
  v_rows integer;
begin
  update public.delivery_outbox
     set status = 'SENT',
         message_count = greatest(0, coalesce(p_message_count, 0)),
         sent_at = now(),
         lease_owner = null,
         lease_expires_at = null,
         last_error = null,
         updated_at = now()
   where channel = left(trim(p_channel), 32)
     and recipient_id = left(trim(p_recipient_id), 256)
     and event_id = left(trim(p_event_id), 256)
     and phase = left(trim(p_phase), 64)
     and status = 'SENDING'
     and lease_owner = p_lease_owner;
  get diagnostics v_rows = row_count;
  return v_rows = 1;
end;
$$;

create or replace function public.fail_delivery_outbox(
  p_channel text,
  p_recipient_id text,
  p_event_id text,
  p_phase text,
  p_lease_owner text,
  p_message_count integer default 0,
  p_error text default null
)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
declare
  v_rows integer;
begin
  update public.delivery_outbox
     set status = case when greatest(0, coalesce(p_message_count, 0)) > 0 then 'PARTIAL' else 'FAILED' end,
         message_count = greatest(0, coalesce(p_message_count, 0)),
         last_error = left(coalesce(nullif(trim(p_error), ''), 'DELIVERY_FAILED'), 500),
         lease_owner = null,
         lease_expires_at = null,
         updated_at = now()
   where channel = left(trim(p_channel), 32)
     and recipient_id = left(trim(p_recipient_id), 256)
     and event_id = left(trim(p_event_id), 256)
     and phase = left(trim(p_phase), 64)
     and status = 'SENDING'
     and lease_owner = p_lease_owner;
  get diagnostics v_rows = row_count;
  return v_rows = 1;
end;
$$;

grant execute on function public.claim_delivery_outbox(text, text, text, text, text, jsonb, text, integer) to service_role;
grant execute on function public.complete_delivery_outbox(text, text, text, text, text, integer) to service_role;
grant execute on function public.fail_delivery_outbox(text, text, text, text, text, integer, text) to service_role;

comment on table public.delivery_outbox is
  'Durable per-channel, per-recipient event delivery claims and outcomes; unique event identity prevents duplicate sends across runners.';
