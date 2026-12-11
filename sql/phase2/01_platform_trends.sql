-- result: platform_trends
WITH observed AS (
    SELECT p.*,
           LAG(purchase_month, 12) OVER (ORDER BY purchase_month) AS prior_year_month,
           LAG(gmv, 12) OVER (ORDER BY purchase_month) AS prior_year_gmv
    FROM platform_month AS p
    WHERE is_trend_candidate = 1
)
SELECT purchase_month, gmv, valid_order_count, item_count, aov, avg_item_price,
       active_seller_count, avg_seller_gmv, gmv_mom, order_count_mom, active_seller_mom,
       all_order_count, freight_value, prior_year_month,
       CASE WHEN prior_year_month = DATE_SUB(purchase_month, INTERVAL 1 YEAR)
            THEN CAST(CAST(gmv - prior_year_gmv AS DECIMAL(44,20))
                      / NULLIF(prior_year_gmv, 0) AS DECIMAL(24,8)) END AS gmv_yoy
FROM observed
ORDER BY purchase_month;

-- result: platform_period
WITH purchases AS (
    SELECT o.order_id FROM fact_orders AS o JOIN month_calendar AS c USING (purchase_month)
    WHERE c.is_trend_candidate = 1 AND o.order_status = 'delivered'
), items AS (
    SELECT i.* FROM fact_order_items AS i JOIN purchases AS o USING (order_id)
)
SELECT COUNT(DISTINCT seller_id) AS active_seller_count,
       (SELECT COUNT(*) FROM purchases) AS valid_order_count,
       SUM(price_valid) AS item_count, SUM(CASE WHEN price_valid = 1 THEN price END) AS gmv
FROM items;
