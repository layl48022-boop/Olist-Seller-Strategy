-- result: history_orders
-- Complete-history order/seller detail used only for descriptive work.
SELECT s.seller_id, s.order_id, s.order_purchase_timestamp AS purchased_at, s.purchase_month,
       s.seller_gmv AS gmv, s.valid_item_count AS valid_items,
       1 AS completed, s.quality_is_eligible AS quality_scope,
       o.delivered_available_at AS completed_at,
       o.handoff_available_at AS visible_handoff_at, o.review_available_at,
       s.delivered_elapsed_seconds AS delivery_seconds, s.delivered_late,
       s.handoff_late_earliest AS handoff_late,
       s.handoff_late_earliest AS independent_handoff_late,
       s.review_score, s.low_review
FROM seller_order AS s JOIN fact_orders AS o USING (order_id)
WHERE s.order_status = 'delivered' AND s.order_purchase_timestamp < '2018-08-01'
ORDER BY s.seller_id, s.order_purchase_timestamp, s.order_id;

-- result: item_structure
-- Catalog, price and location are source snapshots without versions.
SELECT i.order_id, i.seller_id, i.product_id,
       COALESCE(i.product_category_name, '[missing]') AS category, i.product_category_name_english AS category_en,
       COALESCE(i.seller_state, '[unknown]') AS seller_state, COALESCE(i.customer_state, '[unknown]') AS customer_state,
       CASE WHEN i.price_valid = 1 THEN i.price END AS gmv
FROM fact_order_items AS i
WHERE i.order_purchase_timestamp < '2018-08-01'
ORDER BY i.order_id, i.order_item_id;

-- result: snapshot_orders
-- The runner substitutes the canonical SQL 06 body and binds @feature_cutoff.
WITH snapshot AS (
    __ORDER_SNAPSHOT__
)
SELECT s.seller_id, p.order_id, p.purchased_at, CAST(DATE_FORMAT(p.purchased_at,'%Y-%m-01') AS DATE) AS purchase_month,
       p.completed_before_cutoff AS completed,
       p.completed_at, p.visible_handoff_at, p.review_available_at,
       CASE WHEN p.completed_before_cutoff = 1 THEN s.seller_gmv END AS gmv,
       CASE WHEN p.completed_before_cutoff = 1 THEN s.valid_item_count END AS valid_items,
       p.completed_before_cutoff = 1 AND p.seller_count = 1 AS quality_scope,
       CASE WHEN p.completed_before_cutoff = 1 AND p.seller_count = 1
            THEN TIMESTAMPDIFF(SECOND,p.purchased_at,p.completed_at) END AS delivery_seconds,
       CASE WHEN p.completed_before_cutoff = 1 AND p.seller_count = 1
                 AND DATE(o.order_estimated_delivery_date) >= DATE(p.purchased_at)
            THEN DATE(p.completed_at) > DATE(o.order_estimated_delivery_date) END AS delivered_late,
       CASE WHEN p.completed_before_cutoff = 1 AND p.seller_count = 1 THEN p.handoff_late_earliest END AS handoff_late,
       p.handoff_late_earliest AS independent_handoff_late,
       CASE WHEN p.completed_before_cutoff = 1 AND p.seller_count = 1 THEN p.review_score END AS review_score,
       CASE WHEN p.completed_before_cutoff = 1 AND p.seller_count = 1 THEN p.review_score BETWEEN 1 AND 2 END AS low_review
FROM snapshot AS p
JOIN seller_order AS s USING (order_id)
JOIN raw_orders AS o USING (order_id)
ORDER BY s.seller_id,p.purchased_at,p.order_id;
