-- Performance hardening: evaluate auth.role() once per statement in news-bot RLS.
drop policy if exists "service role full access deduped_digests" on news_bot.deduped_digests;
create policy "service role full access deduped_digests"
on news_bot.deduped_digests
for all to public
using ((select auth.role()) = 'service_role')
with check ((select auth.role()) = 'service_role');

drop policy if exists "service role full access raw_events" on news_bot.raw_events;
create policy "service role full access raw_events"
on news_bot.raw_events
for all to public
using ((select auth.role()) = 'service_role')
with check ((select auth.role()) = 'service_role');

drop policy if exists "service role full access sent_log" on news_bot.sent_log;
create policy "service role full access sent_log"
on news_bot.sent_log
for all to public
using ((select auth.role()) = 'service_role')
with check ((select auth.role()) = 'service_role');
