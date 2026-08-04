-- Product discovery display fields.
-- Apply this once in the Supabase SQL editor or the team's migration runner.
-- `tags` and `best_for` already exist in the current product schema and are
-- reused by the search index as structured matching attributes.

alter table public.products
    add column if not exists image_url text;

alter table public.products
    add column if not exists product_url text;

