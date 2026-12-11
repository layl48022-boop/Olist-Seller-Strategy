-- Raw records remain intact. These views expose documented eligibility and source events.
-- phase1: ddl
CREATE OR REPLACE SQL SECURITY INVOKER VIEW clean_orders AS
SELECT
    o.order_id,
    o.customer_id,
    o.order_status,
    o.order_purchase_timestamp,
    DATE(o.order_purchase_timestamp) AS purchase_date,
    CAST(DATE_FORMAT(o.order_purchase_timestamp, '%Y-%m-01') AS DATE) AS purchase_month,
    o.order_approved_at,
    o.order_delivered_carrier_date,
    o.order_delivered_customer_date,
    o.order_estimated_delivery_date,
    (o.order_approved_at < o.order_purchase_timestamp) AS approved_before_purchase,
    (o.order_delivered_carrier_date < o.order_purchase_timestamp) AS carrier_before_purchase,
    (o.order_delivered_customer_date < o.order_purchase_timestamp) AS delivery_before_purchase,
    (DATE(o.order_estimated_delivery_date) < DATE(o.order_purchase_timestamp)) AS estimated_day_before_purchase,
    (o.order_delivered_carrier_date < o.order_approved_at) AS carrier_before_approval,
    (o.order_delivered_customer_date < o.order_delivered_carrier_date) AS delivery_before_carrier,
    CASE WHEN o.order_status = 'delivered'
          AND o.order_delivered_customer_date >= o.order_purchase_timestamp
         THEN o.order_delivered_customer_date END AS delivered_available_at,
    CASE WHEN o.order_status = 'delivered'
          AND o.order_delivered_customer_date >= o.order_purchase_timestamp
         THEN TIMESTAMPDIFF(SECOND, o.order_purchase_timestamp, o.order_delivered_customer_date)
         END AS delivered_elapsed_seconds,
    CASE WHEN o.order_status = 'delivered'
          AND o.order_delivered_customer_date >= o.order_purchase_timestamp
          AND DATE(o.order_estimated_delivery_date) >= DATE(o.order_purchase_timestamp)
         THEN DATE(o.order_delivered_customer_date) > DATE(o.order_estimated_delivery_date)
         END AS delivered_late,
    CASE WHEN o.order_delivered_carrier_date >= o.order_purchase_timestamp
          AND (o.order_delivered_customer_date IS NULL
               OR o.order_delivered_carrier_date <= o.order_delivered_customer_date)
         THEN o.order_delivered_carrier_date END AS handoff_available_at
FROM raw_orders AS o;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW clean_item_deadlines AS
SELECT
    i.order_id,
    i.order_item_id,
    i.product_id,
    i.seller_id,
    i.shipping_limit_date,
    i.price,
    i.freight_value,
    COALESCE(i.price >= 0, 0) AS price_valid,
    COALESCE(i.freight_value >= 0, 0) AS freight_valid,
    COALESCE(i.shipping_limit_date >= o.order_purchase_timestamp, 0) AS shipping_limit_chronological,
    COALESCE(i.shipping_limit_date >= o.order_purchase_timestamp
        AND i.shipping_limit_date <= DATE_ADD(o.order_purchase_timestamp, INTERVAL 365 DAY), 0)
        AS shipping_limit_valid
FROM raw_order_items AS i
LEFT JOIN raw_orders AS o ON o.order_id = i.order_id;

-- Filter by review_available_at before applying ROW_NUMBER in a historical snapshot.
CREATE OR REPLACE SQL SECURITY INVOKER VIEW quality_review_candidates AS
SELECT
    r.source_row,
    r.order_id,
    r.review_id,
    r.review_score,
    r.review_creation_date,
    r.review_answer_timestamp AS review_available_at
FROM raw_order_reviews AS r
JOIN raw_orders AS o ON o.order_id = r.order_id
WHERE r.review_score BETWEEN 1 AND 5
  AND r.review_creation_date >= DATE(o.order_purchase_timestamp)
  AND r.review_answer_timestamp >= o.order_purchase_timestamp
  AND r.review_answer_timestamp >= r.review_creation_date;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW review_order AS
WITH ranked AS (
    SELECT
        r.*,
        ROW_NUMBER() OVER (
            PARTITION BY r.order_id
            ORDER BY r.review_available_at, r.review_creation_date, r.review_id, r.source_row
        ) AS first_row,
        ROW_NUMBER() OVER (
            PARTITION BY r.order_id
            ORDER BY r.review_available_at DESC, r.review_creation_date DESC,
                r.review_id DESC, r.source_row DESC
        ) AS last_row
    FROM quality_review_candidates AS r
)
SELECT
    order_id,
    COUNT(*) AS eligible_review_rows,
    MAX(CASE WHEN first_row = 1 THEN review_score END) AS first_review_score,
    MAX(CASE WHEN first_row = 1 THEN review_available_at END) AS first_review_available_at,
    MAX(CASE WHEN last_row = 1 THEN review_id END) AS review_id,
    MAX(CASE WHEN last_row = 1 THEN source_row END) AS last_review_source_row,
    MAX(CASE WHEN last_row = 1 THEN review_score END) AS review_score,
    MAX(CASE WHEN last_row = 1 THEN review_creation_date END) AS review_creation_date,
    MAX(CASE WHEN last_row = 1 THEN review_available_at END) AS review_available_at
FROM ranked
GROUP BY order_id;

CREATE OR REPLACE SQL SECURITY INVOKER VIEW payment_order AS
SELECT
    order_id,
    COUNT(*) AS payment_record_count,
    COUNT(payment_value) AS payment_value_count,
    SUM(payment_value) AS payment_amount
FROM raw_order_payments
GROUP BY order_id;
