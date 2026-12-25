-- Keep the database-managed RLS event trigger operational while preventing
-- direct invocation through the public PostgREST/RPC surface.
--
-- The existing ensure_rls event trigger remains attached to this function.
-- Its owner and service_role EXECUTE grants are intentionally preserved.
-- This migration is safe to replay and is a no-op if the function is absent.
DO $migration$
DECLARE
    target_function regprocedure := to_regprocedure('public.rls_auto_enable()');
BEGIN
    IF target_function IS NULL THEN
        RAISE NOTICE 'public.rls_auto_enable() is absent; client EXECUTE revocation skipped';
        RETURN;
    END IF;

    EXECUTE format(
        'REVOKE EXECUTE ON FUNCTION %s FROM PUBLIC, anon, authenticated',
        target_function
    );
END;
$migration$;
