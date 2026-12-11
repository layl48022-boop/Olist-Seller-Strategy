-- Orders retain every source order, including orders without item rows.
-- phase1: ddl
CREATE TABLE IF NOT EXISTS fact_orders (
    order_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    customer_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    customer_unique_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    order_status VARCHAR(32),
    order_purchase_timestamp DATETIME,
    purchase_date DATE,
    purchase_month DATE,
    order_approved_at DATETIME,
    order_delivered_carrier_date DATETIME,
    order_delivered_customer_date DATETIME,
    order_estimated_delivery_date DATETIME,
    customer_state VARCHAR(2),
    customer_city VARCHAR(255),
    item_count INT UNSIGNED NOT NULL,
    seller_count INT UNSIGNED NOT NULL,
    is_single_seller TINYINT UNSIGNED NOT NULL,
    review_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    review_score TINYINT UNSIGNED,
    review_creation_date DATETIME,
    review_available_at DATETIME,
    review_is_valid TINYINT UNSIGNED NOT NULL,
    low_review TINYINT UNSIGNED,
    payment_record_count INT UNSIGNED NOT NULL,
    payment_value_count INT UNSIGNED NOT NULL,
    payment_amount DECIMAL(24,2),
    approved_before_purchase TINYINT UNSIGNED,
    carrier_before_purchase TINYINT UNSIGNED,
    delivery_before_purchase TINYINT UNSIGNED,
    estimated_day_before_purchase TINYINT UNSIGNED,
    carrier_before_approval TINYINT UNSIGNED,
    delivery_before_carrier TINYINT UNSIGNED,
    delivered_available_at DATETIME,
    delivered_elapsed_seconds BIGINT UNSIGNED,
    delivered_late TINYINT UNSIGNED,
    handoff_available_at DATETIME,
    KEY idx_fact_orders_purchase_date (purchase_date),
    KEY idx_fact_orders_month_status (purchase_month, order_status)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS fact_order_items (
    order_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    order_item_id INT UNSIGNED NOT NULL,
    product_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    seller_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    price DECIMAL(18,2),
    freight_value DECIMAL(18,2),
    shipping_limit_date DATETIME,
    product_category_name VARCHAR(255),
    product_category_name_english VARCHAR(255),
    category_status VARCHAR(20) NOT NULL,
    seller_state VARCHAR(2),
    seller_city VARCHAR(255),
    customer_state VARCHAR(2),
    customer_city VARCHAR(255),
    order_status VARCHAR(32),
    order_purchase_timestamp DATETIME,
    purchase_date DATE,
    purchase_month DATE,
    price_valid TINYINT UNSIGNED NOT NULL,
    freight_valid TINYINT UNSIGNED NOT NULL,
    shipping_limit_chronological TINYINT UNSIGNED NOT NULL,
    shipping_limit_valid TINYINT UNSIGNED NOT NULL,
    PRIMARY KEY (order_id, order_item_id),
    KEY idx_fact_order_items_seller_month (seller_id, purchase_month),
    KEY idx_fact_order_items_product (product_id),
    KEY idx_fact_order_items_month (purchase_month)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

-- phase1: refresh
DELETE FROM fact_orders;

INSERT INTO fact_orders (
    order_id, customer_id, customer_unique_id, order_status, order_purchase_timestamp,
    purchase_date, purchase_month, order_approved_at, order_delivered_carrier_date,
    order_delivered_customer_date, order_estimated_delivery_date, customer_state,
    customer_city, item_count, seller_count, is_single_seller, review_id, review_score,
    review_creation_date, review_available_at, review_is_valid, low_review,
    payment_record_count, payment_value_count, payment_amount, approved_before_purchase,
    carrier_before_purchase, delivery_before_purchase, estimated_day_before_purchase,
    carrier_before_approval, delivery_before_carrier, delivered_available_at,
    delivered_elapsed_seconds, delivered_late, handoff_available_at
)
WITH order_item_counts AS (
    SELECT
        order_id,
        COUNT(*) AS item_count,
        COUNT(seller_id) AS assigned_item_count,
        COUNT(DISTINCT seller_id) AS seller_count
    FROM raw_order_items
    GROUP BY order_id
)
SELECT
    o.order_id, o.customer_id, c.customer_unique_id, o.order_status, o.order_purchase_timestamp,
    o.purchase_date, o.purchase_month, o.order_approved_at, o.order_delivered_carrier_date,
    o.order_delivered_customer_date, o.order_estimated_delivery_date, c.customer_state,
    c.customer_city, COALESCE(i.item_count, 0), COALESCE(i.seller_count, 0),
    COALESCE(i.seller_count = 1 AND i.assigned_item_count = i.item_count, 0),
    r.review_id, r.review_score, r.review_creation_date, r.review_available_at,
    r.review_score IS NOT NULL, r.review_score BETWEEN 1 AND 2,
    COALESCE(p.payment_record_count, 0), COALESCE(p.payment_value_count, 0), p.payment_amount,
    o.approved_before_purchase, o.carrier_before_purchase, o.delivery_before_purchase,
    o.estimated_day_before_purchase, o.carrier_before_approval, o.delivery_before_carrier,
    o.delivered_available_at, o.delivered_elapsed_seconds, o.delivered_late, o.handoff_available_at
FROM clean_orders AS o
LEFT JOIN raw_customers AS c ON c.customer_id = o.customer_id
LEFT JOIN order_item_counts AS i ON i.order_id = o.order_id
LEFT JOIN review_order AS r ON r.order_id = o.order_id
LEFT JOIN payment_order AS p ON p.order_id = o.order_id;

DELETE FROM fact_order_items;

INSERT INTO fact_order_items (
    order_id, order_item_id, product_id, seller_id, price, freight_value,
    shipping_limit_date, product_category_name, product_category_name_english, category_status,
    seller_state, seller_city, customer_state, customer_city, order_status,
    order_purchase_timestamp, purchase_date, purchase_month, price_valid, freight_valid,
    shipping_limit_chronological, shipping_limit_valid
)
SELECT
    i.order_id, i.order_item_id, i.product_id, i.seller_id, i.price, i.freight_value,
    i.shipping_limit_date, p.product_category_name, t.product_category_name_english,
    CASE
        WHEN p.product_id IS NULL THEN 'product_unmatched'
        WHEN p.product_category_name IS NULL THEN 'missing'
        WHEN t.product_category_name_english IS NULL THEN 'untranslated'
        ELSE 'translated'
    END,
    s.seller_state, s.seller_city, o.customer_state, o.customer_city, o.order_status,
    o.order_purchase_timestamp, o.purchase_date, o.purchase_month, i.price_valid,
    i.freight_valid, i.shipping_limit_chronological, i.shipping_limit_valid
FROM clean_item_deadlines AS i
LEFT JOIN fact_orders AS o ON o.order_id = i.order_id
LEFT JOIN raw_sellers AS s ON s.seller_id = i.seller_id
LEFT JOIN raw_products AS p ON p.product_id = i.product_id
LEFT JOIN raw_category_translation AS t ON t.product_category_name = p.product_category_name;
