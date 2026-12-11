-- Validation queries are read-only. All critical_checks counters must be zero.
-- phase1: query
-- result: critical_checks
WITH source_items AS (
    SELECT
        i.order_id, i.order_item_id, i.seller_id, i.product_id, i.price, i.freight_value,
        o.order_status, o.order_purchase_timestamp
    FROM raw_order_items AS i
    LEFT JOIN raw_orders AS o ON o.order_id = i.order_id
), source_item_counts AS (
    SELECT order_id, COUNT(*) AS item_count, COUNT(DISTINCT seller_id) AS seller_count
    FROM raw_order_items
    GROUP BY order_id
), month_gmv AS (
    SELECT purchase_month, SUM(gmv) AS seller_gmv
    FROM seller_month
    GROUP BY purchase_month
)
SELECT
    (SELECT COUNT(*) - COUNT(DISTINCT order_id) FROM raw_orders) AS raw_order_key_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT order_id, order_item_id) FROM raw_order_items)
        AS raw_item_key_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT seller_id) FROM raw_sellers) AS raw_seller_key_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT product_id) FROM raw_products) AS raw_product_key_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT customer_id) FROM raw_customers) AS raw_customer_key_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT product_category_name) FROM raw_category_translation)
        AS raw_category_key_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT order_id, review_id) FROM raw_order_reviews)
        AS raw_review_key_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT order_id, payment_sequential) FROM raw_order_payments)
        AS raw_payment_key_issues,
    (SELECT COUNT(*) FROM raw_orders AS o
        LEFT JOIN raw_customers AS c ON o.customer_id = c.customer_id WHERE c.customer_id IS NULL)
        AS order_customer_fk_issues,
    (SELECT COUNT(*) FROM raw_order_items AS i
        LEFT JOIN raw_orders AS o ON o.order_id = i.order_id
        LEFT JOIN raw_products AS p ON p.product_id = i.product_id
        LEFT JOIN raw_sellers AS s ON s.seller_id = i.seller_id
        WHERE o.order_id IS NULL OR p.product_id IS NULL OR s.seller_id IS NULL)
        AS item_fk_issues,
    (SELECT COUNT(*) FROM raw_order_reviews AS r
        LEFT JOIN raw_orders AS o ON o.order_id = r.order_id WHERE o.order_id IS NULL)
        AS review_fk_issues,
    (SELECT COUNT(*) FROM raw_order_payments AS p
        LEFT JOIN raw_orders AS o ON o.order_id = p.order_id WHERE o.order_id IS NULL)
        AS payment_fk_issues,
    ABS((SELECT COUNT(*) FROM raw_orders) - (SELECT COUNT(*) FROM fact_orders))
        AS orders_count_delta,
    ABS((SELECT COUNT(*) FROM raw_order_items) - (SELECT COUNT(*) FROM fact_order_items))
        AS items_count_delta,
    (SELECT COUNT(*) FROM source_items AS r
        LEFT JOIN fact_order_items AS f USING (order_id, order_item_id)
        WHERE f.order_id IS NULL OR NOT (r.price <=> f.price) OR NOT (r.freight_value <=> f.freight_value)
          OR NOT (r.order_status <=> f.order_status) OR NOT (r.seller_id <=> f.seller_id)
          OR NOT (r.product_id <=> f.product_id) OR NOT (r.order_purchase_timestamp <=> f.order_purchase_timestamp))
        AS item_mapping_issues,
    (SELECT COUNT(*) FROM fact_orders AS o
        LEFT JOIN source_item_counts AS i ON i.order_id = o.order_id
        WHERE o.item_count <> COALESCE(i.item_count, 0) OR o.seller_count <> COALESCE(i.seller_count, 0))
        AS fact_order_grain_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT order_id) FROM fact_orders) AS fact_order_key_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT order_id, order_item_id) FROM fact_order_items)
        AS fact_item_key_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT seller_id, order_id) FROM seller_order)
        AS seller_order_key_issues,
    (SELECT COUNT(*) - COUNT(DISTINCT seller_id, purchase_month) FROM seller_month)
        AS seller_month_key_issues,
    ABS((SELECT COUNT(DISTINCT seller_id, order_id) FROM raw_order_items)
        - (SELECT COUNT(*) FROM seller_order)) AS seller_order_count_delta,
    ABS((SELECT COUNT(DISTINCT seller_id,
                CAST(DATE_FORMAT(order_purchase_timestamp, '%Y-%m-01') AS DATE))
         FROM source_items WHERE order_status = 'delivered')
        - (SELECT COUNT(*) FROM seller_month)) AS seller_month_count_delta,
    ABS(COALESCE((SELECT SUM(price) FROM source_items WHERE order_status = 'delivered' AND price >= 0), 0)
        - COALESCE((SELECT SUM(gmv) FROM seller_month), 0)) AS delivered_gmv_delta,
    ABS(COALESCE((SELECT SUM(freight_value) FROM source_items
        WHERE order_status = 'delivered' AND freight_value >= 0), 0)
        - COALESCE((SELECT SUM(freight_value) FROM seller_month), 0)) AS delivered_freight_delta,
    (SELECT COUNT(*) FROM platform_month AS p
        LEFT JOIN month_gmv AS m ON p.purchase_month = m.purchase_month
        WHERE NOT (p.gmv <=> CASE WHEN p.valid_order_count = 0 THEN 0 ELSE m.seller_gmv END))
        AS seller_month_gmv_mismatches,
    (SELECT COUNT(*) FROM seller_order
        WHERE quality_is_eligible = 0 AND (delivered_late IS NOT NULL
             OR delivered_elapsed_seconds IS NOT NULL OR review_score IS NOT NULL
             OR handoff_late_earliest IS NOT NULL OR handoff_late_latest IS NOT NULL))
        AS ineligible_seller_quality_rows,
    (SELECT COUNT(*) FROM fact_orders
        WHERE (delivered_available_at IS NOT NULL AND
             (delivered_available_at < order_purchase_timestamp OR order_status <> 'delivered'))
             OR (review_available_at IS NOT NULL AND review_available_at < order_purchase_timestamp))
        AS impossible_availability_times,
    (SELECT COUNT(*) FROM fact_orders WHERE purchase_month IS NULL OR order_status IS NULL)
        AS order_month_or_status_missing,
    ABS(COALESCE((SELECT SUM(payment_value) FROM raw_order_payments), 0)
        - COALESCE((SELECT SUM(payment_amount) FROM fact_orders), 0)) AS payment_amount_delta,
    (SELECT COUNT(*) FROM fact_orders
        WHERE order_status = 'delivered' AND delivered_available_at IS NOT NULL
          AND DATE(order_estimated_delivery_date) >= purchase_date
          AND DATE(order_delivered_customer_date) = DATE(order_estimated_delivery_date)
          AND NOT (delivered_late <=> 0)) AS same_day_delivery_errors,
    (SELECT COUNT(*) FROM fact_orders
        WHERE order_status = 'delivered' AND delivered_available_at IS NOT NULL
          AND DATE(order_estimated_delivery_date) >= purchase_date
          AND DATEDIFF(order_delivered_customer_date, order_estimated_delivery_date) = 1
          AND NOT (delivered_late <=> 1)) AS next_day_delivery_errors,
    (SELECT COUNT(*) FROM seller_month
        WHERE (delivery_duration_eligible_count = 0 AND average_delivery_days IS NOT NULL)
           OR (delivery_eligible_count = 0 AND delivery_late_rate IS NOT NULL)
           OR (handoff_eligible_count = 0 AND handoff_late_rate IS NOT NULL)
           OR (review_eligible_count = 0 AND low_review_rate IS NOT NULL)
           OR (single_seller_order_count = 0 AND review_coverage IS NOT NULL))
        AS zero_denominator_errors;

-- result: core_metrics
WITH item_metrics AS (
    SELECT
        SUM(CASE WHEN price_valid = 1 THEN price END) AS gmv,
        SUM(CASE WHEN freight_valid = 1 THEN freight_value END) AS freight_value,
        SUM(price_valid) AS item_count,
        COUNT(DISTINCT seller_id) AS active_seller_count
    FROM fact_order_items
    WHERE order_status = 'delivered'
), order_metrics AS (
    SELECT
        COUNT(*) AS all_order_count,
        SUM(order_status = 'delivered') AS valid_order_count,
        SUM(order_status = 'canceled') AS canceled_order_count,
        SUM(order_status NOT IN ('delivered', 'canceled')) AS unfinished_order_count,
        SUM(CASE WHEN order_status = 'delivered' THEN payment_amount END) AS delivered_payment_amount,
        COUNT(delivered_late) AS delivery_eligible_count,
        COALESCE(SUM(delivered_late), 0) AS delivery_late_count
    FROM fact_orders
)
SELECT
    i.*, o.*, d.*,
    CAST(CAST(i.gmv AS DECIMAL(44,20)) / NULLIF(o.valid_order_count, 0) AS DECIMAL(24,6)) AS aov,
    CAST(CAST(i.gmv AS DECIMAL(44,20)) / NULLIF(i.item_count, 0) AS DECIMAL(24,6)) AS avg_item_price,
    CAST(CAST(i.gmv AS DECIMAL(44,20)) / NULLIF(i.active_seller_count, 0) AS DECIMAL(24,6)) AS avg_seller_gmv,
    CAST(CAST(o.canceled_order_count AS DECIMAL(44,20)) / NULLIF(o.all_order_count, 0) AS DECIMAL(24,8)) AS cancellation_rate,
    CAST(CAST(o.unfinished_order_count AS DECIMAL(44,20)) / NULLIF(o.all_order_count, 0) AS DECIMAL(24,8)) AS unfinished_order_rate,
    CAST(CAST(o.delivery_late_count AS DECIMAL(44,20)) / NULLIF(o.delivery_eligible_count, 0) AS DECIMAL(24,8)) AS delivery_late_rate
FROM item_metrics AS i
CROSS JOIN order_metrics AS o
CROSS JOIN platform_delivery_duration AS d;

-- result: orders_without_items
SELECT
    order_status,
    COUNT(*) AS status_order_count,
    SUM(item_count = 0) AS without_items_count,
    CAST(CAST(SUM(item_count = 0) AS DECIMAL(44,20)) / NULLIF(COUNT(*), 0) AS DECIMAL(24,8)) AS without_items_share
FROM fact_orders
GROUP BY order_status
ORDER BY status_order_count DESC, order_status;

-- result: order_grains
WITH item_groups AS (
    SELECT
        order_id,
        COUNT(DISTINCT product_category_name)
            + MAX(product_category_name IS NULL) AS category_groups,
        COUNT(DISTINCT seller_state) + MAX(seller_state IS NULL) AS seller_states
    FROM fact_order_items
    GROUP BY order_id
), by_order AS (
    SELECT o.*, g.category_groups, g.seller_states
    FROM fact_orders AS o
    LEFT JOIN item_groups AS g ON g.order_id = o.order_id
), populations AS (
    SELECT 'all_orders' AS scope
    UNION ALL SELECT 'delivered'
)
SELECT
    p.scope,
    COUNT(*) AS platform_order_count,
    SUM(item_count = 0) AS orders_without_items,
    SUM(item_count > 1) AS multi_item_order_count,
    CAST(CAST(SUM(item_count > 1) AS DECIMAL(44,20)) / NULLIF(COUNT(*), 0) AS DECIMAL(24,8)) AS multi_item_share,
    SUM(seller_count) AS seller_order_count,
    SUM(is_single_seller) AS single_seller_order_count,
    SUM(seller_count > 1) AS multi_seller_order_count,
    CAST(CAST(SUM(seller_count > 1) AS DECIMAL(44,20)) / NULLIF(COUNT(*), 0) AS DECIMAL(24,8)) AS multi_seller_share,
    SUM(COALESCE(category_groups, 0) > 1) AS cross_category_order_count,
    SUM(COALESCE(seller_states, 0) > 1) AS cross_seller_state_order_count
FROM populations AS p
JOIN by_order AS o ON p.scope = 'all_orders' OR o.order_status = 'delivered'
GROUP BY p.scope
ORDER BY p.scope;

-- result: review_sensitivity
SELECT * FROM quality_review_sensitivity ORDER BY scope;

-- result: handoff_sensitivity
SELECT * FROM quality_handoff_sensitivity ORDER BY rule_name;

-- result: date_issues
WITH item_dates AS (
    SELECT
        COUNT(*) AS item_count,
        SUM(shipping_limit_date IS NULL) AS shipping_limit_missing,
        SUM(shipping_limit_chronological = 0 AND shipping_limit_date IS NOT NULL)
            AS shipping_limit_before_purchase_or_unverifiable,
        SUM(shipping_limit_chronological = 1 AND shipping_limit_valid = 0) AS shipping_limit_above_365_days,
        MAX(shipping_limit_date) AS max_shipping_limit_date
    FROM fact_order_items
), order_dates AS (
    SELECT
        SUM(order_approved_at IS NULL) AS approval_missing_all,
        SUM(order_delivered_carrier_date IS NULL) AS handoff_missing_all,
        SUM(order_delivered_customer_date IS NULL) AS delivery_missing_all,
        SUM(order_status = 'delivered' AND order_approved_at IS NULL) AS approval_missing_delivered,
        SUM(order_status = 'delivered' AND order_delivered_carrier_date IS NULL) AS handoff_missing_delivered,
        SUM(order_status = 'delivered' AND order_delivered_customer_date IS NULL) AS delivery_missing_delivered,
        SUM(approved_before_purchase = 1) AS approvals_before_purchase,
        SUM(carrier_before_purchase = 1) AS handoffs_before_purchase,
        SUM(delivery_before_purchase = 1) AS deliveries_before_purchase,
        SUM(estimated_day_before_purchase = 1) AS estimated_days_before_purchase,
        SUM(carrier_before_approval = 1) AS handoffs_before_approval,
        SUM(delivery_before_carrier = 1) AS deliveries_before_handoff
    FROM fact_orders
)
SELECT o.*, i.*
FROM order_dates AS o
CROSS JOIN item_dates AS i;

-- result: quality_coverage_by_seller_count
WITH grouped AS (
    SELECT
        CASE WHEN seller_count > 1 THEN 'multiple_sellers'
             WHEN is_single_seller = 1 THEN 'one_seller'
             ELSE 'unassigned' END AS seller_scope,
        COUNT(*) AS applicable_order_count,
        COUNT(handoff_available_at) AS valid_handoff_events,
        COUNT(delivered_elapsed_seconds) AS delivery_duration_eligible_count,
        COUNT(delivered_late) AS delivery_eligible_count,
        COUNT(review_score) AS review_eligible_count
    FROM fact_orders
    WHERE order_status = 'delivered'
    GROUP BY seller_scope
)
SELECT
    grouped.*,
    CAST(CAST(review_eligible_count AS DECIMAL(44,20)) / NULLIF(applicable_order_count, 0) AS DECIMAL(24,8)) AS review_coverage,
    CAST(CAST(delivery_eligible_count AS DECIMAL(44,20)) / NULLIF(applicable_order_count, 0) AS DECIMAL(24,8)) AS delivery_coverage
FROM grouped
ORDER BY seller_scope;

-- result: category_coverage
SELECT
    category_status,
    COUNT(*) AS item_count,
    COUNT(DISTINCT product_id) AS transacted_product_count,
    COALESCE(SUM(order_status = 'delivered'), 0) AS delivered_item_count,
    SUM(CASE WHEN order_status = 'delivered' AND price_valid = 1 THEN price END) AS delivered_gmv
FROM fact_order_items
GROUP BY category_status
ORDER BY category_status;

-- result: payment_geo
SELECT
    (SELECT COUNT(*) FROM raw_order_payments) AS payment_rows,
    (SELECT COUNT(*) FROM payment_order) AS payment_orders,
    (SELECT COUNT(*) FROM payment_order WHERE payment_record_count > 1) AS multiple_payment_orders,
    (SELECT COUNT(*) FROM fact_orders WHERE payment_record_count = 0) AS orders_without_payments,
    (SELECT COUNT(*) FROM raw_geolocation) AS geolocation_rows,
    (SELECT COUNT(DISTINCT geolocation_zip_code_prefix) FROM raw_geolocation) AS geolocation_zip_prefixes;

-- result: status_total
SELECT
    order_status,
    COUNT(*) AS order_count,
    CAST(CAST(COUNT(*) AS DECIMAL(44,20)) / NULLIF(SUM(COUNT(*)) OVER (), 0) AS DECIMAL(24,8)) AS order_status_share
FROM fact_orders
GROUP BY order_status
ORDER BY order_count DESC, order_status;

-- result: month_coverage
SELECT * FROM month_calendar ORDER BY purchase_month;

-- result: quality_eligibility_sensitivity
WITH review_post_signature AS (
    SELECT
        r.order_id, r.review_score,
        ROW_NUMBER() OVER (
            PARTITION BY r.order_id
            ORDER BY r.review_available_at DESC, r.review_creation_date DESC,
                r.review_id DESC, r.source_row DESC
        ) AS choice
    FROM quality_review_candidates AS r
    JOIN fact_orders AS o ON o.order_id = r.order_id
    WHERE r.review_available_at >= o.delivered_available_at
), eligible AS (
    SELECT
        o.order_id, o.delivered_late, o.low_review,
        CASE WHEN o.delivered_available_at IS NOT NULL AND o.order_estimated_delivery_date IS NOT NULL
             THEN DATE(o.delivered_available_at) > DATE(o.order_estimated_delivery_date) END
             AS late_allow_invalid_estimate,
        CASE WHEN COALESCE(o.delivery_before_carrier, 0) = 0 THEN o.delivered_late END
             AS late_exclude_reversed_handoff,
        r.review_score BETWEEN 1 AND 2 AS post_signature_low
    FROM fact_orders AS o
    LEFT JOIN review_post_signature AS r ON r.order_id = o.order_id AND r.choice = 1
    WHERE o.order_status = 'delivered'
), rules AS (
    SELECT 'delivery_confirmed' AS rule_name
    UNION ALL SELECT 'delivery_allow_invalid_estimate'
    UNION ALL SELECT 'delivery_exclude_reversed_handoff'
    UNION ALL SELECT 'review_confirmed'
    UNION ALL SELECT 'review_post_signature_only'
), candidates AS (
    SELECT
        r.rule_name,
        CASE r.rule_name
            WHEN 'delivery_confirmed' THEN e.delivered_late
            WHEN 'delivery_allow_invalid_estimate' THEN e.late_allow_invalid_estimate
            WHEN 'delivery_exclude_reversed_handoff' THEN e.late_exclude_reversed_handoff
            WHEN 'review_confirmed' THEN e.low_review
            WHEN 'review_post_signature_only' THEN e.post_signature_low
        END AS outcome
    FROM eligible AS e CROSS JOIN rules AS r
)
SELECT
    rule_name,
    COUNT(*) AS applicable_order_count,
    COUNT(outcome) AS eligible_order_count,
    COALESCE(SUM(outcome), 0) AS event_count,
    CAST(CAST(COALESCE(SUM(outcome), 0) AS DECIMAL(44,20)) / NULLIF(COUNT(outcome), 0) AS DECIMAL(24,8)) AS event_rate
FROM candidates
GROUP BY rule_name
ORDER BY rule_name;

-- result: review_time_audit
SELECT
    COUNT(*) AS raw_reviews,
    COUNT(DISTINCT r.review_id) AS distinct_review_ids,
    COUNT(DISTINCT r.order_id) AS distinct_review_orders,
    SUM(r.review_score IS NULL OR r.review_score NOT BETWEEN 1 AND 5) AS invalid_scores,
    SUM(r.review_creation_date IS NULL OR r.review_answer_timestamp IS NULL) AS missing_event_dates,
    SUM(COALESCE(r.review_answer_timestamp < r.review_creation_date, 0)) AS answer_before_creation,
    SUM(COALESCE(r.review_creation_date < DATE(o.order_purchase_timestamp), 0)) AS creation_day_before_purchase,
    SUM(COALESCE(r.review_answer_timestamp < o.order_purchase_timestamp, 0)) AS answer_before_purchase,
    SUM(COALESCE(r.review_answer_timestamp < o.order_delivered_customer_date, 0)) AS answer_before_signature,
    SUM(COALESCE(r.review_creation_date < DATE(o.order_delivered_customer_date), 0)) AS creation_day_before_signature,
    (SELECT COUNT(*) FROM quality_review_candidates) AS eligible_candidate_rows
FROM raw_order_reviews AS r
LEFT JOIN raw_orders AS o ON o.order_id = r.order_id;

-- result: amount_audit
SELECT
    COUNT(*) AS item_count,
    SUM(price IS NULL) AS price_missing,
    SUM(COALESCE(price < 0, 0)) AS price_negative,
    SUM(COALESCE(price = 0, 0)) AS price_zero,
    SUM(freight_value IS NULL) AS freight_missing,
    SUM(COALESCE(freight_value < 0, 0)) AS freight_negative,
    SUM(COALESCE(freight_value = 0, 0)) AS freight_zero,
    (SELECT COUNT(*) FROM raw_order_payments WHERE payment_value IS NULL) AS payment_missing,
    (SELECT COUNT(*) FROM raw_order_payments WHERE payment_value < 0) AS payment_negative,
    (SELECT COUNT(*) FROM raw_order_payments WHERE payment_value = 0) AS payment_zero
FROM raw_order_items;

-- result: shipping_deadline_audit
SELECT
    COUNT(*) AS applicable_single_seller_orders,
    SUM(item_count > 1) AS multiple_item_orders,
    SUM(valid_deadline_count < item_count) AS orders_with_incomplete_deadline,
    SUM(valid_deadline_count > 0 AND valid_deadline_count < item_count) AS orders_with_partial_deadline,
    SUM(COALESCE(shipping_limit_earliest <> shipping_limit_latest, 0)) AS orders_with_distinct_valid_deadlines
FROM seller_order
WHERE quality_is_eligible = 1;
