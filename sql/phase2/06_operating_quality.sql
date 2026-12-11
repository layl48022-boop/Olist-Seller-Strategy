-- result: monthly_quality
WITH ordered AS (
    SELECT o.purchase_month, o.delivered_elapsed_seconds AS seconds,
           ROW_NUMBER() OVER (PARTITION BY o.purchase_month ORDER BY o.delivered_elapsed_seconds, o.order_id) AS pos,
           COUNT(*) OVER (PARTITION BY o.purchase_month) AS n
    FROM fact_orders AS o JOIN month_calendar AS c USING (purchase_month)
    WHERE c.is_trend_candidate = 1 AND o.delivered_elapsed_seconds IS NOT NULL
), median AS (
    SELECT purchase_month, COUNT(*) AS p50_sample_count,
           CAST(AVG(CASE WHEN pos IN ((n + 1) DIV 2, (n + 2) DIV 2)
                         THEN CAST(seconds AS DECIMAL(44,20)) END) / 86400 AS DECIMAL(24,8)) AS delivery_p50_days
    FROM ordered GROUP BY purchase_month
)
SELECT q.*, p.all_order_count, p.canceled_order_count, p.cancellation_rate,
       p.unfinished_order_count, p.unfinished_order_rate,
       mid.p50_sample_count, mid.delivery_p50_days
FROM platform_month_quality AS q JOIN platform_month AS p USING (purchase_month)
LEFT JOIN median AS mid USING (purchase_month)
WHERE p.is_trend_candidate = 1 ORDER BY q.purchase_month;

-- result: grouped_quality
WITH order_item_groups AS (
    SELECT i.order_id, MAX(i.seller_state) AS seller_state, MAX(i.customer_state) AS customer_state,
           COUNT(DISTINCT COALESCE(i.product_category_name, '[missing]')) AS category_count,
           MAX(COALESCE(i.product_category_name, '[missing]')) AS category
    FROM fact_order_items AS i JOIN month_calendar AS c USING (purchase_month)
    WHERE c.is_trend_candidate = 1 AND i.order_status = 'delivered'
    GROUP BY i.order_id
), order_quality AS (
    SELECT s.order_id, s.seller_id, l.category_count, l.category,
           CASE WHEN l.seller_state IS NULL OR l.customer_state IS NULL THEN 'unknown_state'
                WHEN l.seller_state = l.customer_state THEN 'within_state' ELSE 'cross_state' END AS route,
           s.delivered_elapsed_seconds AS seconds, s.delivered_late, s.review_score, s.low_review,
           s.handoff_late_earliest AS handoff_late
    FROM seller_order AS s JOIN order_item_groups AS l USING (order_id)
    JOIN month_calendar AS c ON c.purchase_month = s.purchase_month
    WHERE c.is_trend_candidate = 1 AND s.quality_is_eligible = 1
), seller_totals AS (
    SELECT s.seller_id, SUM(s.gmv) AS gmv
    FROM seller_month AS s JOIN month_calendar AS c USING (purchase_month)
    WHERE c.is_trend_candidate = 1 GROUP BY s.seller_id
), ranked_sellers AS (
    SELECT seller_id, ROW_NUMBER() OVER (ORDER BY gmv DESC, seller_id) AS pos, COUNT(*) OVER () AS n
    FROM seller_totals
), cohorts AS (
    SELECT 'route' AS quality_group, route AS segment, '-' AS subgroup, order_quality.* FROM order_quality
    UNION ALL SELECT 'category', category, '-', order_quality.* FROM order_quality WHERE category_count = 1
    UNION ALL SELECT 'category_route', category, route, order_quality.* FROM order_quality WHERE category_count = 1
    UNION ALL
    SELECT 'head', CASE WHEN r.pos <= CEIL(r.n * 0.10) THEN 'period_top10' ELSE 'others' END,
           '-', q.* FROM order_quality AS q JOIN ranked_sellers AS r USING (seller_id)
), ordered AS (
    SELECT cohorts.*,
           ROW_NUMBER() OVER (PARTITION BY quality_group, segment, subgroup ORDER BY seconds IS NULL, seconds, order_id) AS pos,
           COUNT(seconds) OVER (PARTITION BY quality_group, segment, subgroup) AS duration_n
    FROM cohorts
), pooled AS (
    SELECT quality_group, segment, subgroup, COUNT(*) AS applicable_order_count,
           COUNT(seconds) AS delivery_duration_eligible_count,
           SUM(seconds) AS seconds_total,
           CAST(AVG(CASE WHEN pos IN ((duration_n + 1) DIV 2, (duration_n + 2) DIV 2)
                         THEN CAST(seconds AS DECIMAL(44,20)) END) / 86400 AS DECIMAL(24,8)) AS delivery_p50_days,
           COALESCE(SUM(delivered_late), 0) AS delivery_late_count, COUNT(delivered_late) AS delivery_eligible_count,
           COALESCE(SUM(low_review), 0) AS low_review_count, COUNT(review_score) AS review_eligible_count,
           SUM(review_score) AS review_score_total,
           COALESCE(SUM(handoff_late), 0) AS handoff_late_count, COUNT(handoff_late) AS handoff_eligible_count
    FROM ordered GROUP BY quality_group, segment, subgroup
)
SELECT pooled.*,
       CAST(CAST(seconds_total AS DECIMAL(44,20)) / NULLIF(delivery_duration_eligible_count * 86400, 0) AS DECIMAL(24,8)) AS average_delivery_days,
       CAST(CAST(delivery_late_count AS DECIMAL(44,20)) / NULLIF(delivery_eligible_count, 0) AS DECIMAL(24,8)) AS delivery_late_rate,
       CAST(CAST(low_review_count AS DECIMAL(44,20)) / NULLIF(review_eligible_count, 0) AS DECIMAL(24,8)) AS low_review_rate,
       CAST(CAST(review_score_total AS DECIMAL(44,20)) / NULLIF(review_eligible_count, 0) AS DECIMAL(24,8)) AS average_review_score,
       CAST(CAST(review_eligible_count AS DECIMAL(44,20)) / NULLIF(applicable_order_count, 0) AS DECIMAL(24,8)) AS review_coverage,
       CAST(CAST(handoff_late_count AS DECIMAL(44,20)) / NULLIF(handoff_eligible_count, 0) AS DECIMAL(24,8)) AS handoff_late_rate
FROM pooled ORDER BY quality_group, segment, subgroup;
