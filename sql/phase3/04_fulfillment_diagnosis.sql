-- result: fulfillment_orders
WITH item_groups AS (
    SELECT i.order_id, MAX(i.seller_state) AS seller_state, MAX(i.customer_state) AS customer_state,
           COUNT(DISTINCT COALESCE(i.product_category_name,'[missing]')) AS category_count,
           MAX(COALESCE(i.product_category_name,'[missing]')) AS category
    FROM fact_order_items i JOIN month_calendar c USING(purchase_month)
    WHERE c.is_trend_candidate=1 AND i.order_status='delivered'
    GROUP BY i.order_id
), nodes AS (
    SELECT o.order_id,o.purchase_month,o.is_single_seller, s.seller_id,
           CASE WHEN i.category_count=1 THEN i.category ELSE '[multiple]' END AS category,
           CASE WHEN o.is_single_seller=1 THEN i.seller_state END AS seller_state,
           i.customer_state,
           CASE WHEN o.is_single_seller<>1 THEN 'multiple_sellers'
                WHEN i.seller_state IS NULL OR i.customer_state IS NULL THEN 'unknown'
                WHEN i.seller_state=i.customer_state THEN 'within' ELSE 'cross' END AS route,
           CASE WHEN o.handoff_available_at IS NOT NULL AND o.delivered_available_at IS NOT NULL
                THEN TIMESTAMPDIFF(SECOND,o.order_purchase_timestamp,o.handoff_available_at) END AS pre_seconds,
           CASE WHEN o.handoff_available_at IS NOT NULL AND o.delivered_available_at IS NOT NULL
                THEN TIMESTAMPDIFF(SECOND,o.handoff_available_at,o.delivered_available_at) END AS post_seconds,
           o.delivered_elapsed_seconds AS delivery_seconds, o.delivered_late,
           CASE WHEN DATE(o.order_estimated_delivery_date) >= o.purchase_date
                THEN DATEDIFF(o.order_estimated_delivery_date,o.purchase_date) END AS promise_days,
           CASE WHEN o.delivered_late IS NOT NULL
                THEN DATEDIFF(o.delivered_available_at,o.order_estimated_delivery_date) END AS deviation_days,
           s.handoff_late_earliest AS handoff_late,o.review_score,o.low_review
    FROM fact_orders o JOIN month_calendar c USING(purchase_month)
    LEFT JOIN item_groups i USING(order_id)
    LEFT JOIN seller_order s ON s.order_id=o.order_id AND s.is_single_seller=1
    WHERE c.is_trend_candidate=1 AND o.order_status='delivered'
)
SELECT * FROM nodes ORDER BY order_id;
