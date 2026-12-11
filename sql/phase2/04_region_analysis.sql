-- result: state_trade
WITH items AS (
    SELECT i.* FROM fact_order_items AS i JOIN month_calendar AS c USING (purchase_month)
    WHERE c.is_trend_candidate = 1 AND i.order_status = 'delivered'
), sides AS (
    SELECT 'seller' AS side, COALESCE(seller_state, '[unknown]') AS state, items.* FROM items
    UNION ALL
    SELECT 'customer', COALESCE(customer_state, '[unknown]'), items.* FROM items
), grouped AS (
    SELECT side, state, SUM(CASE WHEN price_valid = 1 THEN price END) AS gmv,
           COUNT(DISTINCT order_id) AS valid_order_count, COUNT(DISTINCT seller_id) AS active_seller_count
    FROM sides GROUP BY side, state
)
SELECT grouped.*,
       CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(valid_order_count, 0) AS DECIMAL(24,6)) AS aov,
       CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(active_seller_count, 0) AS DECIMAL(24,6)) AS avg_seller_gmv,
       CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(SUM(gmv) OVER (PARTITION BY side), 0) AS DECIMAL(24,8)) AS gmv_share
FROM grouped ORDER BY side, gmv DESC, state;

-- result: state_category
WITH items AS (
    SELECT i.* FROM fact_order_items AS i JOIN month_calendar AS c USING (purchase_month)
    WHERE c.is_trend_candidate = 1 AND i.order_status = 'delivered'
), states AS (
    SELECT 'seller' AS side, COALESCE(seller_state, '[unknown]') AS state, items.* FROM items
    UNION ALL
    SELECT 'customer', COALESCE(customer_state, '[unknown]'), items.* FROM items
), grouped AS (
    SELECT side, state, COALESCE(product_category_name, '[missing]') AS category,
           MAX(product_category_name_english) AS category_en,
           COUNT(DISTINCT order_id) AS valid_order_count,
           SUM(CASE WHEN price_valid = 1 THEN price END) AS gmv
    FROM states GROUP BY side, state, category
)
SELECT grouped.*,
       ROW_NUMBER() OVER (PARTITION BY side, state ORDER BY gmv DESC, category) AS category_rank,
       CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(SUM(gmv) OVER (PARTITION BY side, state), 0) AS DECIMAL(24,8)) AS state_gmv_share
FROM grouped ORDER BY side, state, category_rank;

-- result: trade_routes
WITH items AS (
    SELECT i.*, CASE WHEN seller_state IS NULL OR customer_state IS NULL THEN 'unknown_state'
                     WHEN seller_state = customer_state THEN 'within_state' ELSE 'cross_state' END AS route
    FROM fact_order_items AS i JOIN month_calendar AS c USING (purchase_month)
    WHERE c.is_trend_candidate = 1 AND i.order_status = 'delivered'
), route_totals AS (
    SELECT route, SUM(CASE WHEN price_valid = 1 THEN price END) AS gmv,
           COUNT(DISTINCT order_id) AS valid_order_count, SUM(price_valid) AS item_count,
           SUM(CASE WHEN freight_valid = 1 THEN freight_value END) AS freight_value,
           SUM(freight_valid) AS eligible_freight_items
    FROM items GROUP BY route
)
SELECT route_totals.*, CAST(CAST(freight_value AS DECIMAL(44,20)) / NULLIF(eligible_freight_items, 0)
                     AS DECIMAL(24,6)) AS avg_item_freight
FROM route_totals ORDER BY route;

-- result: state_month
SELECT i.purchase_month, COALESCE(i.seller_state, '[unknown]') AS state,
       SUM(CASE WHEN i.price_valid = 1 THEN i.price END) AS gmv,
       COUNT(DISTINCT i.order_id) AS valid_order_count, COUNT(DISTINCT i.seller_id) AS active_seller_count
FROM fact_order_items AS i JOIN month_calendar AS c USING (purchase_month)
WHERE c.is_trend_candidate = 1 AND i.order_status = 'delivered'
GROUP BY i.purchase_month, state
ORDER BY i.purchase_month, gmv DESC, state;
