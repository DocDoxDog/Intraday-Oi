-- Broker-confirmed order/deal ledger. Separate from OHLC paper-path outcomes.
-- No order placement permission is granted by this schema.
create table if not exists public.trade_execution_events (
    event_id uuid primary key default gen_random_uuid(),
    schema_version text not null default 'broker-execution-v1',
    broker text not null,
    account_alias text not null,
    broker_event_id text not null,
    plan_id uuid,
    client_order_id text,
    broker_order_id text,
    broker_position_id text,
    broker_deal_id text,
    event_type text not null check (event_type in (
        'ORDER_SUBMITTED','ORDER_ACCEPTED','ORDER_REJECTED',
        'ORDER_CANCELLED','ORDER_EXPIRED','DEAL',
        'POSITION_SNAPSHOT','SLTP_CHANGED'
    )),
    occurred_at timestamptz not null,
    instrument text not null,
    side text check (side is null or side in ('LONG','SHORT')),
    deal_side text,
    deal_entry text check (deal_entry is null or deal_entry in ('IN','OUT','OUT_BY','INOUT')),
    order_type text,
    order_status text,
    position_status text,
    requested_volume numeric,
    volume numeric,
    position_volume numeric,
    price numeric,
    avg_entry_price numeric,
    first_fill_at timestamptz,
    stop_loss numeric,
    take_profit numeric,
    floating_pnl numeric,
    realized_profit numeric not null default 0,
    commission numeric not null default 0,
    swap numeric not null default 0,
    fee numeric not null default 0,
    currency text,
    reason text,
    source text not null default 'BROKER_ADAPTER',
    event_payload jsonb not null default '{}'::jsonb,
    received_at timestamptz not null default now(),
    constraint trade_execution_events_positive_volume_chk
        check (volume is null or (volume >= 0 and volume < 'Infinity'::numeric)),
    constraint trade_execution_events_positive_price_chk
        check (price is null or (price > 0 and price < 'Infinity'::numeric)),
    constraint trade_execution_events_idempotency_uq
        unique (broker, account_alias, broker_event_id)
);

create index if not exists trade_execution_events_plan_time_idx
    on public.trade_execution_events(plan_id, occurred_at desc);
create index if not exists trade_execution_events_position_time_idx
    on public.trade_execution_events(broker, account_alias, broker_position_id, occurred_at);
create index if not exists trade_execution_events_order_time_idx
    on public.trade_execution_events(broker, account_alias, broker_order_id, occurred_at);
create index if not exists trade_execution_events_received_idx
    on public.trade_execution_events(received_at desc);

create table if not exists public.trade_execution_orders (
    execution_order_id uuid primary key default gen_random_uuid(),
    broker text not null,
    account_alias text not null,
    broker_order_id text not null,
    plan_id uuid,
    client_order_id text,
    instrument text not null,
    side text check (side is null or side in ('LONG','SHORT')),
    order_type text,
    status text not null default 'UNKNOWN' check (status in (
        'UNKNOWN','SUBMITTED','WORKING','PARTIALLY_FILLED','FILLED',
        'PARTIALLY_FILLED_REJECTED','PARTIALLY_FILLED_CANCELLED',
        'PARTIALLY_FILLED_EXPIRED','FILL_REPORTED_TOTAL_UNKNOWN','REJECTED','CANCELLED','EXPIRED'
    )),
    requested_volume numeric,
    filled_volume numeric not null default 0,
    remaining_volume numeric,
    avg_fill_price numeric,
    first_fill_at timestamptz,
    last_fill_at timestamptz,
    submitted_at timestamptz,
    accepted_at timestamptz,
    terminal_at timestamptz,
    last_event_at timestamptz,
    event_count integer not null default 0,
    broker_confirmed boolean not null default false,
    broker_order_reported boolean not null default true,
    execution_mode text not null default 'BROKER_CONFIRMED'
        check (execution_mode = 'BROKER_CONFIRMED'),
    updated_at timestamptz not null default now(),
    constraint trade_execution_orders_identity_uq
        unique (broker, account_alias, broker_order_id),
    constraint trade_execution_orders_volumes_chk
        check (
            filled_volume >= 0
            and (requested_volume is null or requested_volume >= 0)
            and (remaining_volume is null or remaining_volume >= 0)
        )
);

create index if not exists trade_execution_orders_plan_status_idx
    on public.trade_execution_orders(plan_id, status, updated_at desc);

create table if not exists public.trade_execution_positions (
    execution_position_id uuid primary key default gen_random_uuid(),
    broker text not null,
    account_alias text not null,
    broker_position_id text not null,
    plan_id uuid,
    instrument text not null,
    side text check (side is null or side in ('LONG','SHORT')),
    status text not null default 'UNKNOWN' check (status in (
        'UNKNOWN','OPEN','PARTIALLY_CLOSED','CLOSED','RECONCILIATION_REQUIRED'
    )),
    initial_volume numeric not null default 0,
    open_volume numeric not null default 0,
    closed_volume numeric not null default 0,
    avg_entry_price numeric,
    avg_exit_price numeric,
    first_fill_at timestamptz,
    last_fill_at timestamptz,
    closed_at timestamptz,
    floating_pnl numeric,
    realized_profit numeric not null default 0,
    commission numeric not null default 0,
    swap numeric not null default 0,
    fee numeric not null default 0,
    realized_net_pnl numeric not null default 0,
    currency text,
    current_stop_loss numeric,
    current_take_profit numeric,
    executed_targets jsonb not null default '[]'::jsonb,
    exit_reason_counts jsonb not null default '{}'::jsonb,
    closed_by text,
    reconciliation_flags jsonb not null default '[]'::jsonb,
    last_event_at timestamptz,
    event_count integer not null default 0,
    broker_confirmed boolean not null default false,
    fill_deal_confirmed boolean not null default false,
    snapshot_confirmed boolean not null default false,
    fill_time_status text not null default 'UNKNOWN',
    execution_mode text not null default 'BROKER_CONFIRMED'
        check (execution_mode = 'BROKER_CONFIRMED'),
    updated_at timestamptz not null default now(),
    constraint trade_execution_positions_identity_uq
        unique (broker, account_alias, broker_position_id),
    constraint trade_execution_positions_volumes_chk
        check (
            initial_volume >= 0
            and open_volume >= 0
            and closed_volume >= 0
        )
);

create index if not exists trade_execution_positions_active_idx
    on public.trade_execution_positions(instrument, status, updated_at desc);
create index if not exists trade_execution_positions_plan_idx
    on public.trade_execution_positions(plan_id, status, updated_at desc);

alter table public.trade_execution_events enable row level security;
alter table public.trade_execution_orders enable row level security;
alter table public.trade_execution_positions enable row level security;

revoke all on public.trade_execution_events from anon, authenticated;
revoke all on public.trade_execution_orders from anon, authenticated;
revoke all on public.trade_execution_positions from anon, authenticated;
grant all on public.trade_execution_events to service_role;
grant all on public.trade_execution_orders to service_role;
grant all on public.trade_execution_positions to service_role;

comment on table public.trade_execution_events is
    'Append-only broker execution event ledger. A price touching Entry/TP is not a broker event.';
comment on table public.trade_execution_orders is
    'Broker-confirmed order projection. Filled volume and average fill price come from deal events.';
comment on table public.trade_execution_positions is
    'Broker-confirmed position projection with partial-close volume and realized P&L.';
