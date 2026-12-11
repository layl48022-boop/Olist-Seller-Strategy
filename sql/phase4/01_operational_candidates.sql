-- result: historical_item_structure
-- Used alongside Phase 3 snapshot_orders and Phase 1 SQL 06.
-- Catalog and addresses are static source fields. Only purchases before T join the historical profile.
SELECT i.order_id, i.seller_id, i.product_id,
       COALESCE(i.product_category_name, '[missing]') AS category,
       i.product_category_name_english AS category_en,
       COALESCE(i.seller_state, '[unknown]') AS seller_state,
       COALESCE(i.customer_state, '[unknown]') AS customer_state,
       CASE WHEN i.price_valid = 1 THEN i.price END AS gmv
FROM fact_order_items AS i
WHERE i.order_purchase_timestamp < @feature_cutoff
ORDER BY i.order_id, i.order_item_id;
