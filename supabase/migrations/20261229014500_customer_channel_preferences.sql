-- Add optional channel identities/preferences without creating customers,
-- changing active status, or granting entitlements.
ALTER TABLE public.customers
    ADD COLUMN IF NOT EXISTS want_telegram boolean NOT NULL DEFAULT true,
    ADD COLUMN IF NOT EXISTS line_user_id text,
    ADD COLUMN IF NOT EXISTS want_line boolean NOT NULL DEFAULT true;

COMMENT ON COLUMN public.customers.want_telegram IS
    'Whether this active customer accepts Telegram analyst delivery. Defaults true for backward compatibility; active status and GOLD entitlement gates still apply.';
COMMENT ON COLUMN public.customers.line_user_id IS
    'LINE user identifier explicitly linked by the customer; NULL means no LINE destination is registered.';
COMMENT ON COLUMN public.customers.want_line IS
    'Whether this active customer accepts LINE analyst delivery. Defaults true for backward compatibility; active status and GOLD entitlement gates still apply.';
