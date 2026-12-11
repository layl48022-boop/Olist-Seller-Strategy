-- Run with olist_strategy already selected. See docs/mysql_setup.md for
-- provisioning the schema and scoped account independently of project runs.
-- CSV headers are preserved. source_row is the logical data record number.
-- Candidate business keys are not enforced here so raw conflicts remain auditable.

CREATE TABLE IF NOT EXISTS raw_orders (
    source_row BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    order_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    customer_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    order_status VARCHAR(32),
    order_purchase_timestamp DATETIME,
    order_approved_at DATETIME,
    order_delivered_carrier_date DATETIME,
    order_delivered_customer_date DATETIME,
    order_estimated_delivery_date DATETIME,
    KEY ix_raw_orders_order (order_id),
    KEY ix_raw_orders_customer (customer_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS raw_order_items (
    source_row BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    order_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    order_item_id INT,
    product_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    seller_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    shipping_limit_date DATETIME,
    price DECIMAL(18, 2),
    freight_value DECIMAL(18, 2),
    KEY ix_raw_order_items_order (order_id, order_item_id),
    KEY ix_raw_order_items_product (product_id),
    KEY ix_raw_order_items_seller (seller_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS raw_sellers (
    source_row BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    seller_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    seller_zip_code_prefix VARCHAR(5) CHARACTER SET ascii COLLATE ascii_bin,
    seller_city VARCHAR(100),
    seller_state CHAR(2),
    KEY ix_raw_sellers_seller (seller_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS raw_products (
    source_row BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    product_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    product_category_name VARCHAR(100),
    product_name_lenght INT,
    product_description_lenght INT,
    product_photos_qty INT,
    product_weight_g INT,
    product_length_cm INT,
    product_height_cm INT,
    product_width_cm INT,
    KEY ix_raw_products_product (product_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS raw_order_reviews (
    source_row BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    review_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    order_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    review_score INT,
    review_comment_title TEXT,
    review_comment_message TEXT,
    review_creation_date DATETIME,
    review_answer_timestamp DATETIME,
    KEY ix_raw_order_reviews_order (order_id, review_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS raw_customers (
    source_row BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    customer_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    customer_unique_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    customer_zip_code_prefix VARCHAR(5) CHARACTER SET ascii COLLATE ascii_bin,
    customer_city VARCHAR(100),
    customer_state CHAR(2),
    KEY ix_raw_customers_customer (customer_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS raw_category_translation (
    source_row BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    product_category_name VARCHAR(100),
    product_category_name_english VARCHAR(100),
    KEY ix_raw_category_translation_category (product_category_name)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS raw_order_payments (
    source_row BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    order_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    payment_sequential INT,
    payment_type VARCHAR(32),
    payment_installments INT,
    payment_value DECIMAL(18, 2),
    KEY ix_raw_order_payments_order (order_id, payment_sequential)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;

CREATE TABLE IF NOT EXISTS raw_geolocation (
    source_row BIGINT UNSIGNED NOT NULL PRIMARY KEY,
    geolocation_zip_code_prefix VARCHAR(5) CHARACTER SET ascii COLLATE ascii_bin,
    geolocation_lat DECIMAL(24, 20),
    geolocation_lng DECIMAL(24, 20),
    geolocation_city VARCHAR(100),
    geolocation_state CHAR(2),
    KEY ix_raw_geolocation_zip (geolocation_zip_code_prefix)
) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin;
