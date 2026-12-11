-- Set @feature_cutoff to a DATETIME before running this query.
-- Purchases, signatures, handoffs and review answers exactly at T first become visible after T.
WITH parameters AS (
    SELECT CAST(@feature_cutoff AS DATETIME) AS cutoff
), order_items_by_seller AS (
    SELECT
        order_id,
        COUNT(*) AS seller_count,
        CASE WHEN COUNT(*) = 1 THEN MAX(seller_id) END AS seller_id,
        SUM(item_count) AS item_count,
        SUM(valid_count) AS valid_deadline_count,
        MIN(earliest) AS earliest_deadline,
        MAX(latest) AS latest_deadline
    FROM seller_item_rollup
    GROUP BY order_id
), ranked_reviews AS (
    SELECT
        r.*,
        ROW_NUMBER() OVER (
            PARTITION BY r.order_id
            ORDER BY r.review_available_at DESC, r.review_creation_date DESC,
                     r.review_id DESC, r.source_row DESC
        ) AS choice
    FROM quality_review_candidates AS r
    CROSS JOIN parameters AS p
    WHERE r.review_available_at < p.cutoff
), visible_events AS (
    SELECT
        o.order_id,
        o.order_purchase_timestamp AS purchased_at,
        p.cutoff AS feature_cutoff,
        o.delivered_available_at < p.cutoff AS completed_before_cutoff,
        CASE WHEN o.delivered_available_at < p.cutoff THEN o.delivered_available_at END AS completed_at,
        CASE WHEN o.order_delivered_carrier_date >= o.order_purchase_timestamp
               AND o.order_delivered_carrier_date < p.cutoff
               AND (o.order_delivered_customer_date IS NULL OR o.order_delivered_customer_date >= p.cutoff
                    OR o.order_delivered_carrier_date <= o.order_delivered_customer_date)
             THEN o.order_delivered_carrier_date END AS visible_handoff_at,
        a.seller_count, a.seller_id, a.item_count, a.valid_deadline_count,
        a.earliest_deadline, a.latest_deadline,
        r.review_id, r.source_row AS review_source_row,
        r.review_score, r.review_available_at
    FROM clean_orders AS o
    CROSS JOIN parameters AS p
    LEFT JOIN order_items_by_seller AS a ON a.order_id = o.order_id
    LEFT JOIN ranked_reviews AS r ON r.order_id = o.order_id AND r.choice = 1
    WHERE o.order_purchase_timestamp < p.cutoff
)
SELECT
    order_id, purchased_at, feature_cutoff,
    COALESCE(completed_before_cutoff, 0) AS completed_before_cutoff, completed_at,
    visible_handoff_at, seller_count, seller_id, item_count, valid_deadline_count,
    earliest_deadline, latest_deadline,
    CASE WHEN seller_count = 1 AND seller_id IS NOT NULL AND valid_deadline_count = item_count
         THEN visible_handoff_at > earliest_deadline END AS handoff_late_earliest,
    CASE WHEN seller_count = 1 AND seller_id IS NOT NULL AND valid_deadline_count = item_count
         THEN visible_handoff_at > latest_deadline END AS handoff_late_latest,
    review_id, review_source_row, review_score, review_available_at
FROM visible_events
ORDER BY order_id;

