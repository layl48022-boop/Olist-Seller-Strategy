-- result: category_month
SELECT c.purchase_month, COALESCE(c.product_category_name, '[missing]') AS category,
       c.product_category_name_english AS category_en, c.category_status, c.gmv,
       c.valid_order_count, c.item_count, c.avg_item_price, c.active_seller_count,
       c.avg_seller_gmv, c.gmv_share
FROM category_month AS c JOIN month_calendar AS m USING (purchase_month)
WHERE m.is_trend_candidate = 1
ORDER BY c.purchase_month, category;

-- result: category_period
WITH items AS (
    SELECT i.*, COALESCE(i.product_category_name, '[missing]') AS category,
           CASE WHEN YEAR(i.purchase_month) = 2017 THEN 'matched_2017' ELSE 'matched_2018' END AS matched_period
    FROM fact_order_items AS i JOIN month_calendar AS c USING (purchase_month)
    WHERE c.is_trend_candidate = 1 AND i.order_status = 'delivered'
), periods AS (
    SELECT 'all_candidate' AS period, items.* FROM items
    UNION ALL
    SELECT matched_period, items.* FROM items WHERE MONTH(purchase_month) BETWEEN 2 AND 7
), aggregates AS (
    SELECT period, category, category_status, MAX(product_category_name_english) AS category_en,
           SUM(CASE WHEN price_valid = 1 THEN price END) AS gmv,
           SUM(price_valid) AS item_count, COUNT(DISTINCT order_id) AS valid_order_count,
           COUNT(DISTINCT seller_id) AS active_seller_count
    FROM periods GROUP BY period, category, category_status
)
SELECT aggregates.*,
       CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(item_count, 0) AS DECIMAL(24,6)) AS avg_item_price,
       CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(active_seller_count, 0) AS DECIMAL(24,6)) AS avg_seller_gmv,
       CAST(CAST(gmv AS DECIMAL(44,20)) / NULLIF(SUM(gmv) OVER (PARTITION BY period), 0) AS DECIMAL(24,8)) AS gmv_share
FROM aggregates ORDER BY period, gmv DESC, category;

-- result: category_concentration
WITH sellers AS (
    SELECT COALESCE(i.product_category_name, '[missing]') AS category, i.seller_id,
           SUM(CASE WHEN i.price_valid = 1 THEN i.price END) AS gmv
    FROM fact_order_items AS i JOIN month_calendar AS c USING (purchase_month)
    WHERE c.is_trend_candidate = 1 AND i.order_status = 'delivered'
    GROUP BY category, i.seller_id
), ranked AS (
    SELECT sellers.*,
           ROW_NUMBER() OVER (PARTITION BY category ORDER BY gmv DESC, seller_id) AS rank_no,
           COUNT(*) OVER (PARTITION BY category) AS n
    FROM sellers
)
SELECT category, MAX(n) AS active_seller_count, SUM(gmv) AS gmv,
       SUM(CASE WHEN rank_no <= CEIL(n * 0.10) THEN gmv ELSE 0 END) AS top10_gmv
FROM ranked GROUP BY category ORDER BY gmv DESC, category;
