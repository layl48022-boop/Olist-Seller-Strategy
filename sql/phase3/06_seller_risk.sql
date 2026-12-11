-- result: matured_outcomes
-- Snapshot cutoff is label_end plus maturity. Do not call on the reserved test in Phase 3.
WITH snapshot AS (
    __ORDER_SNAPSHOT__
)
SELECT s.seller_id, COUNT(*) AS future_observed_orders,
       SUM(p.completed_before_cutoff=1 AND p.seller_count=1) AS matured_single_completed,
       COUNT(CASE WHEN p.completed_before_cutoff=1 AND p.seller_count=1
                  THEN p.handoff_late_earliest END) AS handoff_n,
       SUM(CASE WHEN p.completed_before_cutoff=1 AND p.seller_count=1 AND p.handoff_late_earliest=1
                THEN 1 ELSE 0 END) AS handoff_events,
       COUNT(CASE WHEN p.completed_before_cutoff=1 AND p.seller_count=1
                      AND DATE(o.order_estimated_delivery_date)>=DATE(p.purchased_at)
                  THEN 1 END) AS delivery_n,
       SUM(CASE WHEN p.completed_before_cutoff=1 AND p.seller_count=1
                     AND DATE(o.order_estimated_delivery_date)>=DATE(p.purchased_at)
                     AND DATE(p.completed_at)>DATE(o.order_estimated_delivery_date) THEN 1 ELSE 0 END) AS delivery_events,
       COUNT(CASE WHEN p.completed_before_cutoff=1 AND p.seller_count=1 THEN p.review_score END) AS review_n,
       SUM(CASE WHEN p.completed_before_cutoff=1 AND p.seller_count=1 AND p.review_score BETWEEN 1 AND 2
                THEN 1 ELSE 0 END) AS low_review_events
FROM snapshot p JOIN seller_order s USING(order_id) JOIN raw_orders o USING(order_id)
WHERE p.purchased_at >= @label_start AND p.purchased_at < @label_end
GROUP BY s.seller_id ORDER BY s.seller_id;
