-- Refresh merchant content (FAQs, menu labels, delivery zones) for the Laam
-- demo catalog. Product data comes from tools/ingest_laam.py; this file only
-- updates the policy/FAQ/menu text to match the real brand (laam.com).
--
-- Idempotent: safe to run multiple times.
--
-- Run with:
--   psql "$DATABASE_URL" -f db/migrations/20260817_laam_content.sql

-- 1. Remove legacy FAQ intents superseded by the real Laam content below.
DELETE FROM faq_entries WHERE intent IN ('order_process', 'delivery');

-- 2. FAQs (upsert by intent)
INSERT INTO faq_entries (id, business_id, intent, question, answer, keywords, is_active)
SELECT gen_random_uuid(), b.id, v.intent, v.question, v.answer, v.keywords, true
FROM businesses b
CROSS JOIN (VALUES
  ('delivery_charges',
   'What are your delivery charges?',
   'Shipping fees for Laam are shown at checkout before you pay and may be discounted by a coupon or exclusive offer. We deliver all across Pakistan in 2–4 business days after dispatch.',
   ARRAY['delivery charge','delivery fee','shipping','delivery cost','free delivery','delivery kitne']),
  ('cod_available',
   'Is Cash on Delivery (COD) available?',
   'Yes! Laam supports Cash on Delivery (COD) across Pakistan. You pay the rider when your parcel arrives. We also offer card and digital payment options at checkout.',
   ARRAY['cod','cash on delivery','payment','pay on delivery','cod hoga','cod available']),
  ('delivery_time',
   'How long does delivery take?',
   'After dispatch, delivery takes 2–4 business days within Pakistan and 4–14 business days internationally. Delivery timelines are estimates, not guarantees.',
   ARRAY['delivery time','how long','delivery days','delivery kab','kitne din']),
  ('return_policy',
   'What is your return and exchange policy?',
   'If your item is defective, damaged or not as ordered, message us and we will arrange an exchange or refund. The item must be unused, with tags attached. Return shipping may apply.',
   ARRAY['return','exchange','replace','return policy','damaged','wapis','replacement']),
  ('tracking',
   'How do I track my order?',
   'Once your order ships, tracking details are shared with you via app, email, or WhatsApp message.',
   ARRAY['track order','tracking','where is my order','parcel','dispatch','shipment'])
) v(intent, question, answer, keywords)
WHERE NOT EXISTS (
  SELECT 1 FROM faq_entries f
  WHERE f.business_id = b.id AND f.intent = v.intent
);

-- 3. Delivery zones (flat rate Rs. 250, free above Rs. 10000)
INSERT INTO delivery_zones (id, business_id, city, delivery_fee, estimated_days, cod_available)
SELECT gen_random_uuid(), b.id, v.city, v.fee, v.days, true
FROM businesses b
CROSS JOIN (VALUES
  ('Karachi', 250, '2-3 days'),
  ('Lahore', 250, '2-3 days'),
  ('Islamabad', 250, '3-4 days'),
  ('Other Pakistan', 250, '3-4 days')
) v(city, fee, days)
WHERE NOT EXISTS (
  SELECT 1 FROM delivery_zones d
  WHERE d.business_id = b.id AND d.city = v.city
);