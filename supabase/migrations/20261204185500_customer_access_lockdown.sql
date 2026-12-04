-- Customer delivery tables are internal service-role data.
-- Public/authenticated Data API access is explicitly denied.
alter table public.customers enable row level security;
alter table public.user_entitlements enable row level security;
alter table public.delivery_events enable row level security;

drop policy if exists "deny_public_customers" on public.customers;
create policy "deny_public_customers"
  on public.customers
  for all
  to anon, authenticated
  using (false)
  with check (false);

drop policy if exists "deny_public_user_entitlements" on public.user_entitlements;
create policy "deny_public_user_entitlements"
  on public.user_entitlements
  for all
  to anon, authenticated
  using (false)
  with check (false);

drop policy if exists "deny_public_delivery_events" on public.delivery_events;
create policy "deny_public_delivery_events"
  on public.delivery_events
  for all
  to anon, authenticated
  using (false)
  with check (false);

revoke all privileges on table public.customers from anon, authenticated;
revoke all privileges on table public.user_entitlements from anon, authenticated;
revoke all privileges on table public.delivery_events from anon, authenticated;
