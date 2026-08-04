-- Catalog + menu cleanup applied for the improved product-discovery flow.

-- 1. Remove legacy menu rows that were no longer routed and were hijacking
--    the main-menu label (canonical_intent collapsed product_price/sizes/stock
--    into 'recommendation', so the search option showed 'Price').
DELETE FROM menu_options
WHERE option_key IN ('price', 'prices', 'stock', 'sizes',
                     'product_price', 'product_sizes', 'product_stock')
  AND business_id = (SELECT id FROM businesses ORDER BY id LIMIT 1);

-- 2. Tidy duplicate menu rows: keep the cleanest label per canonical intent,
--    one row per target_intent.
UPDATE menu_options SET
    label = CASE
        WHEN target_intent = 'product_recommendation' THEN 'Search for Clothes'
        WHEN target_intent = 'delivery_info'          THEN 'Delivery & COD'
        WHEN target_intent = 'place_order'            THEN 'Place an order'
        WHEN target_intent = 'human_handoff'          THEN 'Talk to a human'
        ELSE label
    END,
    description = CASE
        WHEN target_intent = 'product_recommendation' THEN 'Find clothes by describing what you want'
        ELSE description
    END;

DELETE FROM menu_options a
USING menu_options b
WHERE a.id <> b.id
  AND a.target_intent = b.target_intent
  AND a.id > b.id;

-- 3. Add a 'Browse by Category' menu option (intent 'category_browse'), placed
--    between recommendation and delivery in the menu ordering.
INSERT INTO menu_options
    (business_id, option_key, label, description, target_intent, sort_order, is_active)
SELECT b.id, 'category', 'Browse by Category', 'Browse products by category',
       'category_browse', 2, true
FROM businesses b
WHERE b.id = (SELECT id FROM businesses ORDER BY id LIMIT 1)
  AND NOT EXISTS (
      SELECT 1 FROM menu_options
      WHERE business_id = b.id AND option_key = 'category'
  );

-- 4. New product-discovery columns that the product cards depend on. Idempotent
--    (the columns may already have been added by an earlier ad-hoc migration).
ALTER TABLE public.products ADD COLUMN IF NOT EXISTS image_url TEXT;
ALTER TABLE public.products ADD COLUMN IF NOT EXISTS product_url TEXT;
