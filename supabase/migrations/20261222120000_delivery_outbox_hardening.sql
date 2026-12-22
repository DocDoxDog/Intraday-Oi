-- 1) SECURITY DEFINER functions are executable by PUBLIC unless revoked, so the
--    publishable key could claim rows and silently suppress customer messages.
revoke all on function public.claim_delivery_outbox(text, text, text, text, text, jsonb, text, integer) from public, anon, authenticated;
revoke all on function public.complete_delivery_outbox(text, text, text, text, text, integer) from public, anon, authenticated;
revoke all on function public.fail_delivery_outbox(text, text, text, text, text, integer, text) from public, anon, authenticated;

-- 2) Poison-job cap: after 5 attempts the claim reports DEAD instead of retrying.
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

  if v_row.attempt_count >= 5 then
    return query select v_row.id, false, 'DEAD', v_row.attempt_count, v_row.payload_hash;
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

