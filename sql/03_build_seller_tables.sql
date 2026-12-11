-- Trading includes delivered multi-seller orders. Seller quality uses only single-seller orders.
-- phase1: ddl
CREATE TABLE IF NOT EXISTS seller_order (
    seller_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    order_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    seller_gmv DECIMAL(24,2),
    item_count INT UNSIGNED NOT NULL,
    valid_item_count INT UNSIGNED NOT NULL,
    freight_value DECIMAL(24,2),
    order_status VARCHAR(32),
    order_purchase_timestamp DATETIME,
    purchase_month DATE,
    is_single_seller TINYINT UNSIGNED NOT NULL,
    quality_is_eligible TINYINT UNSIGNED NOT NULL,
    shipping_limit_earliest DATETIME,
    shipping_limit_latest DATETIME,
    shipping_limit_earliest_no_cap DATETIME,
    valid_deadline_count INT UNSIGNED NOT NULL,
    chronological_deadline_count INT UNSIGNED NOT NULL,
    handoff_late_earliest TINYINT UNSIGNED,
    handoff_late_latest TINYINT UNSIGNED,
    handoff_late_allow_partial TINYINT UNSIGNED,
    handoff_late_no_cap TINYINT UNSIGNED,
    handoff_late_allow_reversed TINYINT UNSIGNED,
    delivered_elapsed_seconds BIGINT UNSIGNED,
    delivered_late TINYINT UNSIGNED,
    review_score TINYINT UNSIGNED,
    low_review TINYINT UNSIGNED,
    PRIMARY KEY (seller_id, order_id),
    KEY idx_seller_order_order (order_id),
    KEY idx_seller_order_month (purchase_month)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS month_calendar (
    purchase_month DATE PRIMARY KEY,
    calendar_days TINYINT UNSIGNED NOT NULL,
    observed_order_days TINYINT UNSIGNED NOT NULL,
    delivered_order_days TINYINT UNSIGNED NOT NULL,
    all_order_count INT UNSIGNED NOT NULL,
    delivered_order_count INT UNSIGNED NOT NULL,
    first_purchase_date DATE,
    last_purchase_date DATE,
    first_delivered_purchase_date DATE,
    last_delivered_purchase_date DATE,
    is_source_boundary TINYINT UNSIGNED NOT NULL,
    is_delivered_boundary TINYINT UNSIGNED NOT NULL,
    month_coverage_status VARCHAR(20) NOT NULL,
    is_trend_candidate TINYINT UNSIGNED NOT NULL
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS seller_month (
    seller_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    purchase_month DATE NOT NULL,
    gmv DECIMAL(24,2),
    valid_order_count INT UNSIGNED NOT NULL,
    item_count INT UNSIGNED NOT NULL,
    freight_value DECIMAL(24,2),
    aov DECIMAL(24,6),
    single_seller_order_count INT UNSIGNED NOT NULL,
    average_delivery_days DECIMAL(16,8),
    delivery_duration_eligible_count INT UNSIGNED NOT NULL,
    delivery_late_count INT UNSIGNED NOT NULL,
    delivery_eligible_count INT UNSIGNED NOT NULL,
    delivery_late_rate DECIMAL(12,8),
    handoff_late_count INT UNSIGNED NOT NULL,
    handoff_eligible_count INT UNSIGNED NOT NULL,
    handoff_late_rate DECIMAL(12,8),
    handoff_late_count_latest INT UNSIGNED NOT NULL,
    handoff_eligible_count_latest INT UNSIGNED NOT NULL,
    handoff_late_rate_latest DECIMAL(12,8),
    review_eligible_count INT UNSIGNED NOT NULL,
    average_review_score DECIMAL(12,8),
    low_review_count INT UNSIGNED NOT NULL,
    low_review_rate DECIMAL(12,8),
    review_coverage DECIMAL(12,8),
    month_coverage_status VARCHAR(20) NOT NULL,
    is_trend_candidate TINYINT UNSIGNED NOT NULL,
    PRIMARY KEY (seller_id, purchase_month),
    KEY idx_seller_month_month (purchase_month)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW seller_item_rollup AS
SELECT
    seller_id, order_id,
    SUM(CASE WHEN price_valid = 1 THEN price END) AS seller_gmv,
    COUNT(*) AS item_count,
    SUM(price_valid) AS valid_item_count,
    SUM(CASE WHEN freight_valid = 1 THEN freight_value END) AS freight_value,
    MIN(CASE WHEN shipping_limit_valid = 1 THEN shipping_limit_date END) AS earliest,
    MAX(CASE WHEN shipping_limit_valid = 1 THEN shipping_limit_date END) AS latest,
    MIN(CASE WHEN shipping_limit_chronological = 1 THEN shipping_limit_date END) AS earliest_no_cap,
    SUM(shipping_limit_valid) AS valid_count,
    SUM(shipping_limit_chronological) AS chronological_count
FROM clean_item_deadlines
GROUP BY seller_id, order_id;

-- phase1: refresh
DELETE FROM seller_order;

INSERT INTO seller_order (
    seller_id, order_id, seller_gmv, item_count, valid_item_count, freight_value,
    order_status, order_purchase_timestamp, purchase_month, is_single_seller,
    quality_is_eligible, shipping_limit_earliest, shipping_limit_latest,
    shipping_limit_earliest_no_cap, valid_deadline_count, chronological_deadline_count,
    handoff_late_earliest, handoff_late_latest, handoff_late_allow_partial,
    handoff_late_no_cap, handoff_late_allow_reversed, delivered_elapsed_seconds,
    delivered_late, review_score, low_review
)
WITH eligible AS (
    SELECT
        i.*,
        o.order_status, o.order_purchase_timestamp, o.purchase_month, o.is_single_seller,
        COALESCE(o.is_single_seller = 1 AND o.order_status = 'delivered', 0) AS quality_is_eligible,
        o.handoff_available_at, o.order_delivered_carrier_date, o.delivered_elapsed_seconds,
        o.delivered_late, o.review_score, o.low_review
    FROM seller_item_rollup AS i
    JOIN fact_orders AS o ON o.order_id = i.order_id
)
SELECT
    seller_id, order_id, seller_gmv, item_count, valid_item_count, freight_value,
    order_status, order_purchase_timestamp, purchase_month, is_single_seller,
    quality_is_eligible, earliest, latest, earliest_no_cap, valid_count, chronological_count,
    CASE WHEN quality_is_eligible = 1 AND valid_count = item_count
         THEN handoff_available_at > earliest END,
    CASE WHEN quality_is_eligible = 1 AND valid_count = item_count
         THEN handoff_available_at > latest END,
    CASE WHEN quality_is_eligible = 1 AND valid_count > 0
         THEN handoff_available_at > earliest END,
    CASE WHEN quality_is_eligible = 1 AND chronological_count = item_count
         THEN handoff_available_at > earliest_no_cap END,
    CASE WHEN quality_is_eligible = 1 AND valid_count = item_count
          AND order_delivered_carrier_date >= order_purchase_timestamp
         THEN order_delivered_carrier_date > earliest END,
    CASE WHEN quality_is_eligible = 1 THEN delivered_elapsed_seconds END,
    CASE WHEN quality_is_eligible = 1 THEN delivered_late END,
    CASE WHEN quality_is_eligible = 1 THEN review_score END,
    CASE WHEN quality_is_eligible = 1 THEN low_review END
FROM eligible;

DELETE FROM month_calendar;

-- One row per calendar month between first and last observed purchase.
-- No source orders in that span means an unobserved month, not established zero demand.
INSERT INTO month_calendar (
    purchase_month, calendar_days, observed_order_days, delivered_order_days,
    all_order_count, delivered_order_count, first_purchase_date, last_purchase_date,
    first_delivered_purchase_date, last_delivered_purchase_date,
    is_source_boundary, is_delivered_boundary, month_coverage_status, is_trend_candidate
)
WITH RECURSIVE monthly_bounds AS (
    SELECT
        MIN(purchase_month) AS first_month,
        MAX(purchase_month) AS last_month,
        MIN(CASE WHEN order_status = 'delivered' THEN purchase_month END) AS first_delivered_month,
        MAX(CASE WHEN order_status = 'delivered' THEN purchase_month END) AS last_delivered_month
    FROM fact_orders
), month_series AS (
    SELECT first_month AS purchase_month, last_month
    FROM monthly_bounds
    WHERE first_month IS NOT NULL
    UNION ALL
    SELECT DATE_ADD(purchase_month, INTERVAL 1 MONTH), last_month
    FROM month_series
    WHERE purchase_month < last_month
), monthly_counts AS (
    SELECT
        purchase_month,
        COUNT(*) AS all_order_count,
        SUM(order_status = 'delivered') AS delivered_order_count,
        COUNT(DISTINCT purchase_date) AS observed_order_days,
        COUNT(DISTINCT CASE WHEN order_status = 'delivered' THEN purchase_date END) AS delivered_order_days,
        MIN(purchase_date) AS first_purchase_date,
        MAX(purchase_date) AS last_purchase_date,
        MIN(CASE WHEN order_status = 'delivered' THEN purchase_date END) AS first_delivered_purchase_date,
        MAX(CASE WHEN order_status = 'delivered' THEN purchase_date END) AS last_delivered_purchase_date
    FROM fact_orders
    WHERE purchase_month IS NOT NULL
    GROUP BY purchase_month
), coverage AS (
    SELECT
        m.purchase_month,
        DAY(LAST_DAY(m.purchase_month)) AS calendar_days,
        COALESCE(c.observed_order_days, 0) AS observed_order_days,
        COALESCE(c.delivered_order_days, 0) AS delivered_order_days,
        COALESCE(c.all_order_count, 0) AS all_order_count,
        COALESCE(c.delivered_order_count, 0) AS delivered_order_count,
        c.first_purchase_date, c.last_purchase_date,
        c.first_delivered_purchase_date, c.last_delivered_purchase_date,
        m.purchase_month IN (b.first_month, b.last_month) AS is_source_boundary,
        COALESCE(m.purchase_month IN (b.first_delivered_month, b.last_delivered_month), 0)
            AS is_delivered_boundary
    FROM month_series AS m
    CROSS JOIN monthly_bounds AS b
    LEFT JOIN monthly_counts AS c ON c.purchase_month = m.purchase_month
), classified AS (
    SELECT
        coverage.*,
        CASE
            WHEN all_order_count = 0 THEN 'no_observation'
            WHEN delivered_order_count = 0 THEN 'no_delivered'
            WHEN is_source_boundary = 1 OR is_delivered_boundary = 1 THEN 'boundary'
            WHEN observed_order_days < calendar_days OR delivered_order_days < calendar_days THEN 'sparse'
            ELSE 'candidate'
        END AS month_coverage_status
    FROM coverage
)
SELECT
    purchase_month, calendar_days, observed_order_days, delivered_order_days,
    all_order_count, delivered_order_count, first_purchase_date, last_purchase_date,
    first_delivered_purchase_date, last_delivered_purchase_date,
    is_source_boundary, is_delivered_boundary, month_coverage_status,
    month_coverage_status = 'candidate'
FROM classified;

DELETE FROM seller_month;

INSERT INTO seller_month (
    seller_id, purchase_month, gmv, valid_order_count, item_count, freight_value, aov,
    single_seller_order_count, average_delivery_days, delivery_duration_eligible_count,
    delivery_late_count, delivery_eligible_count, delivery_late_rate, handoff_late_count,
    handoff_eligible_count, handoff_late_rate, handoff_late_count_latest,
    handoff_eligible_count_latest, handoff_late_rate_latest, review_eligible_count,
    average_review_score, low_review_count, low_review_rate, review_coverage,
    month_coverage_status, is_trend_candidate
)
WITH monthly AS (
    SELECT
        seller_id, purchase_month,
        SUM(seller_gmv) AS gmv,
        COUNT(*) AS valid_order_count,
        SUM(valid_item_count) AS item_count,
        SUM(freight_value) AS freight_value,
        SUM(quality_is_eligible) AS single_seller_order_count,
        COUNT(delivered_elapsed_seconds) AS delivery_duration_eligible_count,
        SUM(delivered_elapsed_seconds) AS delivery_elapsed_seconds_total,
        COALESCE(SUM(delivered_late), 0) AS delivery_late_count,
        COUNT(delivered_late) AS delivery_eligible_count,
        COALESCE(SUM(handoff_late_earliest), 0) AS handoff_late_count,
        COUNT(handoff_late_earliest) AS handoff_eligible_count,
        COALESCE(SUM(handoff_late_latest), 0) AS handoff_late_count_latest,
        COUNT(handoff_late_latest) AS handoff_eligible_count_latest,
        COUNT(review_score) AS review_eligible_count,
        SUM(review_score) AS review_score_total,
        COALESCE(SUM(low_review), 0) AS low_review_count
    FROM seller_order
    WHERE order_status = 'delivered' AND purchase_month IS NOT NULL
    GROUP BY seller_id, purchase_month
)
SELECT
    s.seller_id, s.purchase_month, s.gmv, s.valid_order_count, s.item_count, s.freight_value,
    CAST(CAST(s.gmv AS DECIMAL(44,20)) / NULLIF(s.valid_order_count, 0) AS DECIMAL(24,6)), s.single_seller_order_count,
    CAST(CAST(s.delivery_elapsed_seconds_total AS DECIMAL(44,20)) / NULLIF(s.delivery_duration_eligible_count * 86400, 0) AS DECIMAL(24,8)),
    s.delivery_duration_eligible_count, s.delivery_late_count, s.delivery_eligible_count,
    CAST(CAST(s.delivery_late_count AS DECIMAL(44,20)) / NULLIF(s.delivery_eligible_count, 0) AS DECIMAL(24,8)),
    s.handoff_late_count, s.handoff_eligible_count,
    CAST(CAST(s.handoff_late_count AS DECIMAL(44,20)) / NULLIF(s.handoff_eligible_count, 0) AS DECIMAL(24,8)),
    s.handoff_late_count_latest, s.handoff_eligible_count_latest,
    CAST(CAST(s.handoff_late_count_latest AS DECIMAL(44,20)) / NULLIF(s.handoff_eligible_count_latest, 0) AS DECIMAL(24,8)),
    s.review_eligible_count,
    CAST(CAST(s.review_score_total AS DECIMAL(44,20)) / NULLIF(s.review_eligible_count, 0) AS DECIMAL(24,8)),
    s.low_review_count,
    CAST(CAST(s.low_review_count AS DECIMAL(44,20)) / NULLIF(s.review_eligible_count, 0) AS DECIMAL(24,8)),
    CAST(CAST(s.review_eligible_count AS DECIMAL(44,20)) / NULLIF(s.single_seller_order_count, 0) AS DECIMAL(24,8)),
    m.month_coverage_status, m.is_trend_candidate
FROM monthly AS s
JOIN month_calendar AS m ON m.purchase_month = s.purchase_month;
