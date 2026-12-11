-- result: may_case_orders
-- Historical May diagnostic purchases only. SQL 06 supplies one representative review visible at T.
WITH snapshot AS (
    __ORDER_SNAPSHOT__
), item_region AS (
    SELECT order_id, MIN(seller_state) AS origin_state
    FROM fact_order_items
    WHERE order_purchase_timestamp >= DATE_SUB(@feature_cutoff, INTERVAL 90 DAY)
      AND order_purchase_timestamp < @feature_cutoff
    GROUP BY order_id
)
SELECT p.order_id, p.seller_id, r.origin_state AS seller_state, f.customer_state,
       s.seller_gmv AS gmv, p.handoff_late_earliest AS handoff_late,
       TIMESTAMPDIFF(SECOND, p.purchased_at, p.completed_at) AS delivery_seconds,
       TIMESTAMPDIFF(SECOND, p.visible_handoff_at, p.completed_at) AS post_handoff_seconds,
       CASE WHEN DATE(f.order_estimated_delivery_date) >= DATE(p.purchased_at)
            THEN DATEDIFF(f.order_estimated_delivery_date, p.purchased_at) END AS promised_days,
       CASE WHEN DATE(f.order_estimated_delivery_date) >= DATE(p.purchased_at)
            THEN DATE(p.completed_at) > DATE(f.order_estimated_delivery_date) END AS delivery_late,
       p.review_score,
       CASE WHEN p.review_available_at < p.completed_at THEN 'before_delivery'
            WHEN p.review_available_at >= p.completed_at THEN 'at_or_after_delivery'
       END AS review_timing
FROM snapshot AS p
JOIN seller_order AS s ON s.order_id = p.order_id AND s.seller_id = p.seller_id
JOIN fact_orders AS f ON f.order_id = p.order_id
LEFT JOIN item_region AS r ON r.order_id = p.order_id
WHERE p.seller_count = 1 AND p.completed_before_cutoff = 1
  AND p.purchased_at >= DATE_SUB(@feature_cutoff, INTERVAL 90 DAY)
ORDER BY p.seller_id, p.order_id;
