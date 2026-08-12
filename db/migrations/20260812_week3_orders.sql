-- Week 3: durable customers, COD orders, reminders and export tracking.
-- Safe to run repeatedly in Supabase/PostgreSQL.

create table if not exists customers (
    id uuid primary key default gen_random_uuid(),
    business_id uuid not null references businesses(id) on delete cascade,
    whatsapp_number text not null,
    name text,
    default_delivery_address text,
    last_customer_message_at timestamptz,
    whatsapp_window_started_at timestamptz,
    whatsapp_window_expires_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint uq_customers_business_whatsapp unique (business_id, whatsapp_number)
);

create index if not exists ix_customers_business_whatsapp
    on customers (business_id, whatsapp_number);

create table if not exists orders (
    id uuid primary key default gen_random_uuid(),
    checkout_key text not null unique,
    business_id uuid not null references businesses(id) on delete cascade,
    customer_id uuid not null references customers(id) on delete restrict,
    status text not null default 'pending'
        check (status in ('pending', 'confirmed', 'cancelled')),
    payment_method text not null default 'cod',
    delivery_address text not null,
    currency text not null default 'PKR',
    subtotal numeric(12, 2),
    total numeric(12, 2),
    confirmation_pending_at timestamptz not null,
    confirmed_at timestamptz,
    cancelled_at timestamptz,
    reminder_2h_due_at timestamptz not null,
    reminder_2h_sent_at timestamptz,
    reminder_20h_due_at timestamptz not null,
    reminder_20h_sent_at timestamptz,
    whatsapp_window_expires_at timestamptz not null,
    sheet_export_status text not null default 'pending'
        check (sheet_export_status in ('pending', 'exported', 'failed', 'not_configured')),
    sheet_export_error text,
    sheet_exported_at timestamptz,
    fulfillment_status text not null default 'unfulfilled',
    courier_provider text,
    courier_reference text,
    fulfillment_metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists ix_orders_business_status_created
    on orders (business_id, status, created_at desc);
create index if not exists ix_orders_pending_reminder_2h
    on orders (status, reminder_2h_due_at);
create index if not exists ix_orders_pending_reminder_20h
    on orders (status, reminder_20h_due_at);

create table if not exists order_items (
    id uuid primary key default gen_random_uuid(),
    order_id uuid not null references orders(id) on delete cascade,
    product_id uuid references products(id) on delete set null,
    variant_id uuid references product_variants(id) on delete set null,
    product_name text not null,
    quantity integer not null default 1 check (quantity > 0),
    unit_price numeric(12, 2),
    metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists ix_order_items_order_id on order_items (order_id);
