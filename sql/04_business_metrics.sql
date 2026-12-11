-- Metric views are descriptive. Uses confirmed month and quality rules.
-- phase1: ddl
CREATE OR REPLACE SQL SECURITY INVOKER VIEW platform_month AS
WITH item_metrics AS (
    SELECT
        purchase_month,
        SUM(CASE WHEN price_valid = 1 THEN price END) AS gmv,
        SUM(price_valid) AS item_count,
        SUM(CASE WHEN freight_valid = 1 THEN freight_value END) AS freight_value,
        COUNT(DISTINCT seller_id) AS active_seller_count
    FROM fact_order_items
    WHERE order_status = 'delivered'
    GROUP BY purchase_month
), status_metrics AS (
    SELECT
        purchase_month,
        SUM(order_status = 'canceled') AS canceled_order_count,
        SUM(order_status NOT IN ('delivered', 'canceled')) AS unfinished_order_count
    FROM fact_orders
    WHERE purchase_month IS NOT NULL
    GROUP BY purchase_month
), metrics AS (
    SELECT
        c.purchase_month,
        c.month_coverage_status,
        c.is_trend_candidate,
        c.all_order_count,
        c.calendar_days,
        c.observed_order_days,
        c.delivered_order_days,
        CASE WHEN c.all_order_count > 0 THEN c.delivered_order_count END AS valid_order_count,
        CASE WHEN c.all_order_count > 0 AND c.delivered_order_count = 0 THEN 0
             ELSE i.gmv END AS gmv,
        CASE WHEN c.all_order_count > 0 THEN COALESCE(i.item_count, 0) END AS item_count,
        CASE WHEN c.all_order_count > 0 AND c.delivered_order_count = 0 THEN 0
             ELSE i.freight_value END AS freight_value,
        CASE WHEN c.all_order_count > 0 THEN COALESCE(i.active_seller_count, 0) END AS active_seller_count,
        s.canceled_order_count,
        s.unfinished_order_count
    FROM month_calendar AS c
    LEFT JOIN item_metrics AS i ON i.purchase_month = c.purchase_month
    LEFT JOIN status_metrics AS s ON s.purchase_month = c.purchase_month
), prior AS (
    SELECT
        metrics.*,
        LAG(purchase_month) OVER (ORDER BY purchase_month) AS previous_month,
        LAG(is_trend_candidate) OVER (ORDER BY purchase_month) AS previous_is_trend_candidate,
        LAG(gmv) OVER (ORDER BY purchase_month) AS previous_gmv,
        LAG(valid_order_count) OVER (ORDER BY purchase_month) AS previous_valid_order_count,
        LAG(active_seller_count) OVER (ORDER BY purchase_month) AS previous_active_seller_count
    FROM metrics
)
SELECT
    purchase_month, month_coverage_status, is_trend_candidate, all_order_count,
    calendar_days, observed_order_days, delivered_order_days,
    valid_order_count, gmv, item_count, freight_value, active_seller_count,
    CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(valid_order_count, 0) AS DECIMAL(24,6)) AS aov,
    CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(item_count, 0) AS DECIMAL(24,6)) AS avg_item_price,
    CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(active_seller_count, 0) AS DECIMAL(24,6)) AS avg_seller_gmv,
    canceled_order_count,
    CAST(CAST(canceled_order_count AS DECIMAL(44,20)) / NULLIF(all_order_count, 0) AS DECIMAL(24,8)) AS cancellation_rate,
    unfinished_order_count,
    CAST(CAST(unfinished_order_count AS DECIMAL(44,20)) / NULLIF(all_order_count, 0) AS DECIMAL(24,8)) AS unfinished_order_rate,
    canceled_order_count + unfinished_order_count AS nondelivered_order_count,
    CAST(CAST(canceled_order_count + unfinished_order_count AS DECIMAL(44,20)) / NULLIF(all_order_count, 0) AS DECIMAL(24,8)) AS nondelivered_order_rate,
    CASE WHEN is_trend_candidate = 1 AND previous_is_trend_candidate = 1
              AND previous_month = DATE_SUB(purchase_month, INTERVAL 1 MONTH)
         THEN CAST(CAST(gmv - previous_gmv AS DECIMAL(44,20)) / NULLIF(previous_gmv, 0) AS DECIMAL(24,8)) END AS gmv_mom,
    CASE WHEN is_trend_candidate = 1 AND previous_is_trend_candidate = 1
              AND previous_month = DATE_SUB(purchase_month, INTERVAL 1 MONTH)
         THEN CAST(CAST(CAST(valid_order_count AS SIGNED) - CAST(previous_valid_order_count AS SIGNED) AS DECIMAL(44,20)) / NULLIF(previous_valid_order_count, 0) AS DECIMAL(24,8)) END AS order_count_mom,
    CASE WHEN is_trend_candidate = 1 AND previous_is_trend_candidate = 1
              AND previous_month = DATE_SUB(purchase_month, INTERVAL 1 MONTH)
         THEN CAST(CAST(CAST(active_seller_count AS SIGNED) - CAST(previous_active_seller_count AS SIGNED) AS DECIMAL(44,20)) / NULLIF(previous_active_seller_count, 0) AS DECIMAL(24,8)) END AS active_seller_mom
FROM prior;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW order_status_month AS
SELECT
    purchase_month,
    order_status,
    COUNT(*) AS order_count,
    SUM(COUNT(*)) OVER (PARTITION BY purchase_month) AS all_order_count,
    CAST(CAST(COUNT(*) AS DECIMAL(44,20)) / NULLIF(SUM(COUNT(*)) OVER (PARTITION BY purchase_month), 0) AS DECIMAL(24,8)) AS order_status_share
FROM fact_orders
WHERE purchase_month IS NOT NULL
GROUP BY purchase_month, order_status;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW category_month AS
WITH grouped AS (
    SELECT
        purchase_month,
        product_category_name,
        product_category_name_english,
        category_status,
        SUM(CASE WHEN price_valid = 1 THEN price END) AS gmv,
        SUM(price_valid) AS item_count,
        COUNT(DISTINCT order_id) AS valid_order_count,
        COUNT(DISTINCT seller_id) AS active_seller_count
    FROM fact_order_items
    WHERE order_status = 'delivered'
    GROUP BY purchase_month, product_category_name, product_category_name_english, category_status
)
SELECT
    grouped.*,
    CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(item_count, 0) AS DECIMAL(24,6)) AS avg_item_price,
    CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(active_seller_count, 0) AS DECIMAL(24,6)) AS avg_seller_gmv,
    CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(SUM(gmv) OVER (PARTITION BY purchase_month), 0) AS DECIMAL(24,8)) AS gmv_share
FROM grouped;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW seller_region_month AS
WITH grouped AS (
    SELECT
        purchase_month,
        seller_state,
        SUM(CASE WHEN price_valid = 1 THEN price END) AS gmv,
        SUM(price_valid) AS item_count,
        COUNT(DISTINCT order_id) AS valid_order_count,
        COUNT(DISTINCT seller_id) AS active_seller_count
    FROM fact_order_items
    WHERE order_status = 'delivered'
    GROUP BY purchase_month, seller_state
)
SELECT
    grouped.*,
    CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(active_seller_count, 0) AS DECIMAL(24,6)) AS avg_seller_gmv,
    CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(SUM(gmv) OVER (PARTITION BY purchase_month), 0) AS DECIMAL(24,8)) AS gmv_share
FROM grouped;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW seller_concentration_month AS
WITH ranked AS (
    SELECT
        purchase_month, seller_id, gmv,
        ROW_NUMBER() OVER (PARTITION BY purchase_month ORDER BY gmv DESC, seller_id) AS seller_rank,
        COUNT(*) OVER (PARTITION BY purchase_month) AS active_seller_count,
        SUM(gmv) OVER (PARTITION BY purchase_month) AS monthly_gmv,
        SUM(gmv) OVER (PARTITION BY purchase_month ORDER BY gmv DESC, seller_id
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cumulative_gmv
    FROM seller_month
)
SELECT
    ranked.*,
    CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(monthly_gmv, 0) AS DECIMAL(24,8)) AS gmv_share,
    CAST(CAST(cumulative_gmv AS DECIMAL(44,20)) / NULLIF(monthly_gmv, 0) AS DECIMAL(24,8)) AS cumulative_gmv_share
FROM ranked;

-- Order-level delivery and review use all delivered orders. Handoff uses single-seller orders.
CREATE OR REPLACE SQL SECURITY INVOKER VIEW platform_month_quality AS
WITH order_quality AS (
    SELECT
        purchase_month,
        COUNT(*) AS delivered_order_count,
        SUM(is_single_seller) AS single_seller_order_count,
        COUNT(delivered_elapsed_seconds) AS delivery_duration_eligible_count,
        CAST(CAST(SUM(delivered_elapsed_seconds) AS DECIMAL(44,20)) / NULLIF(COUNT(delivered_elapsed_seconds) * 86400, 0) AS DECIMAL(24,8)) AS average_delivery_days,
        COUNT(delivered_late) AS delivery_eligible_count,
        COALESCE(SUM(delivered_late), 0) AS delivery_late_count,
        COUNT(review_score) AS review_eligible_count,
        CAST(CAST(SUM(review_score) AS DECIMAL(44,20)) / NULLIF(COUNT(review_score), 0) AS DECIMAL(24,8)) AS average_review_score,
        COALESCE(SUM(low_review), 0) AS low_review_count
    FROM fact_orders
    WHERE order_status = 'delivered'
    GROUP BY purchase_month
), handoff AS (
    SELECT
        purchase_month,
        COUNT(handoff_late_earliest) AS handoff_eligible_count,
        COALESCE(SUM(handoff_late_earliest), 0) AS handoff_late_count
    FROM seller_order
    WHERE quality_is_eligible = 1
    GROUP BY purchase_month
)
SELECT
    q.*,
    CAST(CAST(q.delivery_late_count AS DECIMAL(44,20)) / NULLIF(q.delivery_eligible_count, 0) AS DECIMAL(24,8)) AS delivery_late_rate,
    CAST(CAST(q.low_review_count AS DECIMAL(44,20)) / NULLIF(q.review_eligible_count, 0) AS DECIMAL(24,8)) AS low_review_rate,
    CAST(CAST(q.review_eligible_count AS DECIMAL(44,20)) / NULLIF(q.delivered_order_count, 0) AS DECIMAL(24,8)) AS review_coverage,
    COALESCE(h.handoff_eligible_count, 0) AS handoff_eligible_count,
    COALESCE(h.handoff_late_count, 0) AS handoff_late_count,
    CAST(CAST(h.handoff_late_count AS DECIMAL(44,20)) / NULLIF(h.handoff_eligible_count, 0) AS DECIMAL(24,8)) AS handoff_late_rate
FROM order_quality AS q
LEFT JOIN handoff AS h ON h.purchase_month = q.purchase_month;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW quality_review_sensitivity AS
WITH populations AS (
    SELECT 'all_orders' AS scope
    UNION ALL
    SELECT 'delivered'
), scores AS (
    SELECT
        p.scope,
        COUNT(*) AS applicable_order_count,
        COUNT(r.first_review_score) AS eligible_orders_first,
        COUNT(r.review_score) AS eligible_orders_last,
        CAST(CAST(SUM(r.first_review_score) AS DECIMAL(44,20)) / NULLIF(COUNT(r.first_review_score), 0) AS DECIMAL(24,8)) AS average_score_first,
        CAST(CAST(SUM(r.review_score) AS DECIMAL(44,20)) / NULLIF(COUNT(r.review_score), 0) AS DECIMAL(24,8)) AS average_score_last,
        COALESCE(SUM(r.first_review_score BETWEEN 1 AND 2), 0) AS low_orders_first,
        COALESCE(SUM(r.review_score BETWEEN 1 AND 2), 0) AS low_orders_last,
        COALESCE(SUM(r.eligible_review_rows > 1), 0) AS orders_with_multiple_eligible_reviews,
        COALESCE(SUM(r.first_review_score <> r.review_score), 0) AS changed_scores
    FROM populations AS p
    JOIN fact_orders AS o ON p.scope = 'all_orders' OR o.order_status = 'delivered'
    LEFT JOIN review_order AS r ON r.order_id = o.order_id
    GROUP BY p.scope
)
SELECT
    scores.*,
    CAST(CAST(eligible_orders_first AS DECIMAL(44,20)) / NULLIF(applicable_order_count, 0) AS DECIMAL(24,8)) AS coverage_first,
    CAST(CAST(eligible_orders_last AS DECIMAL(44,20)) / NULLIF(applicable_order_count, 0) AS DECIMAL(24,8)) AS coverage_last,
    CAST(CAST(low_orders_first AS DECIMAL(44,20)) / NULLIF(eligible_orders_first, 0) AS DECIMAL(24,8)) AS low_rate_first,
    CAST(CAST(low_orders_last AS DECIMAL(44,20)) / NULLIF(eligible_orders_last, 0) AS DECIMAL(24,8)) AS low_rate_last
FROM scores;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW quality_handoff_sensitivity AS
WITH rules AS (
    SELECT 'earliest_complete' AS rule_name
    UNION ALL SELECT 'latest_complete'
    UNION ALL SELECT 'earliest_allow_partial'
    UNION ALL SELECT 'earliest_no_cap'
    UNION ALL SELECT 'earliest_allow_reversed_handoff'
), candidates AS (
    SELECT
        r.rule_name,
        CASE r.rule_name
            WHEN 'earliest_complete' THEN s.handoff_late_earliest
            WHEN 'latest_complete' THEN s.handoff_late_latest
            WHEN 'earliest_allow_partial' THEN s.handoff_late_allow_partial
            WHEN 'earliest_no_cap' THEN s.handoff_late_no_cap
            WHEN 'earliest_allow_reversed_handoff' THEN s.handoff_late_allow_reversed
        END AS is_late
    FROM rules AS r
    CROSS JOIN seller_order AS s
    WHERE s.quality_is_eligible = 1
)
SELECT
    rule_name,
    COUNT(*) AS applicable_order_count,
    COUNT(is_late) AS eligible_order_count,
    COALESCE(SUM(is_late), 0) AS late_order_count,
    CAST(CAST(COALESCE(SUM(is_late), 0) AS DECIMAL(44,20)) / NULLIF(COUNT(is_late), 0) AS DECIMAL(24,8)) AS late_rate,
    CAST(CAST(COUNT(is_late) AS DECIMAL(44,20)) / NULLIF(COUNT(*), 0) AS DECIMAL(24,8)) AS eligible_coverage
FROM candidates
GROUP BY rule_name;

-- One global eligible population for both average and median. Retain exact seconds until reporting.
CREATE OR REPLACE SQL SECURITY INVOKER VIEW platform_delivery_duration AS
WITH ordered AS (
    SELECT
        delivered_elapsed_seconds AS seconds,
        ROW_NUMBER() OVER (ORDER BY delivered_elapsed_seconds, order_id) AS sequence_number,
        COUNT(*) OVER () AS sample_size
    FROM fact_orders
    WHERE delivered_elapsed_seconds IS NOT NULL
)
SELECT
    COUNT(*) AS delivery_duration_eligible_count,
    CAST(CAST(SUM(seconds) AS DECIMAL(44,20)) / NULLIF(COUNT(*) * 86400, 0) AS DECIMAL(24,8)) AS average_delivery_days,
    CAST(AVG(CASE WHEN sequence_number IN ((sample_size + 1) DIV 2, (sample_size + 2) DIV 2)
                  THEN CAST(seconds AS DECIMAL(44,20)) END) / 86400
         AS DECIMAL(24,8)) AS p50_delivery_days
FROM ordered;
