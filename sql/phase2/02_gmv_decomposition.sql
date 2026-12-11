-- result: growth_pair_inputs
WITH months AS (
    SELECT purchase_month, gmv, valid_order_count, active_seller_count, item_count
    FROM platform_month WHERE is_trend_candidate = 1
), limits AS (
    SELECT MIN(purchase_month) AS first_month, MAX(purchase_month) AS last_month FROM months
), pairs AS (
    SELECT 'monthly' AS pair_type, a.purchase_month AS prior_month, b.purchase_month
    FROM months AS b JOIN months AS a ON a.purchase_month = DATE_SUB(b.purchase_month, INTERVAL 1 MONTH)
    UNION ALL SELECT 'endpoints', first_month, last_month FROM limits
), pair_inputs AS (
    SELECT p.pair_type, p.prior_month, p.purchase_month,
           a.gmv AS prior_gmv, b.gmv, a.valid_order_count AS prior_order_count,
           b.valid_order_count AS order_count, a.active_seller_count AS prior_seller_count,
           b.active_seller_count AS seller_count, a.item_count AS prior_item_count, b.item_count
    FROM pairs AS p JOIN months AS a ON a.purchase_month = p.prior_month
    JOIN months AS b ON b.purchase_month = p.purchase_month
)
SELECT pair_inputs.*,
       ROUND((CAST(order_count AS SIGNED) - CAST(prior_order_count AS SIGNED))
          * (CAST(gmv AS DECIMAL(44,20)) / order_count + CAST(prior_gmv AS DECIMAL(44,20)) / prior_order_count) / 2, 2) AS order_scale_sql,
       ROUND((CAST(seller_count AS SIGNED) - CAST(prior_seller_count AS SIGNED))
          * (CAST(gmv AS DECIMAL(44,20)) / seller_count + CAST(prior_gmv AS DECIMAL(44,20)) / prior_seller_count) / 2, 2) AS seller_scale_sql
FROM pair_inputs ORDER BY pair_type, purchase_month;

-- result: seller_movements
WITH months AS (
    SELECT purchase_month FROM month_calendar WHERE is_trend_candidate = 1
), limits AS (
    SELECT MIN(purchase_month) AS first_month, MAX(purchase_month) AS last_month FROM months
), pairs AS (
    SELECT 'monthly' AS pair_type, a.purchase_month AS prior_month, b.purchase_month
    FROM months AS b JOIN months AS a ON a.purchase_month = DATE_SUB(b.purchase_month, INTERVAL 1 MONTH)
    UNION ALL SELECT 'endpoints', first_month, last_month FROM limits
), by_seller AS (
    SELECT p.pair_type, p.prior_month, p.purchase_month, s.seller_id,
           MAX(s.purchase_month = p.prior_month) AS was_active,
           MAX(s.purchase_month = p.purchase_month) AS now_active,
           SUM(CASE WHEN s.purchase_month = p.prior_month THEN COALESCE(s.gmv, 0) ELSE 0 END) AS prior_gmv,
           SUM(CASE WHEN s.purchase_month = p.purchase_month THEN COALESCE(s.gmv, 0) ELSE 0 END) AS gmv
    FROM pairs AS p JOIN seller_month AS s ON s.purchase_month IN (p.prior_month, p.purchase_month)
    GROUP BY p.pair_type, p.prior_month, p.purchase_month, s.seller_id
), labeled AS (
    SELECT by_seller.*,
           CASE WHEN was_active = 1 AND now_active = 1 THEN 'both'
                WHEN now_active = 1 THEN 'current_only' ELSE 'prior_only' END AS cohort
    FROM by_seller
)
SELECT pair_type, prior_month, purchase_month, cohort, COUNT(*) AS seller_count,
       SUM(prior_gmv) AS prior_gmv, SUM(gmv) AS gmv, SUM(gmv - prior_gmv) AS delta_gmv
FROM labeled
GROUP BY pair_type, prior_month, purchase_month, cohort
ORDER BY pair_type, purchase_month, cohort;

-- result: previous_head_growth
WITH eligible AS (
    SELECT purchase_month FROM month_calendar WHERE is_trend_candidate = 1
), pairs AS (
    SELECT a.purchase_month AS prior_month, b.purchase_month
    FROM eligible AS b JOIN eligible AS a ON a.purchase_month = DATE_SUB(b.purchase_month, INTERVAL 1 MONTH)
), by_seller AS (
    SELECT p.prior_month, p.purchase_month, s.seller_id,
           SUM(CASE WHEN s.purchase_month = p.prior_month THEN COALESCE(s.gmv, 0) ELSE 0 END) AS prior_gmv,
           SUM(CASE WHEN s.purchase_month = p.purchase_month THEN COALESCE(s.gmv, 0) ELSE 0 END) AS gmv
    FROM pairs AS p JOIN seller_month AS s ON s.purchase_month IN (p.prior_month, p.purchase_month)
    GROUP BY p.prior_month, p.purchase_month, s.seller_id
), labeled AS (
    SELECT b.*, CASE WHEN c.seller_rank <= CEIL(c.active_seller_count * 0.10) THEN 'prior_top10'
                     ELSE 'others' END AS cohort
    FROM by_seller AS b LEFT JOIN seller_concentration_month AS c
      ON c.purchase_month = b.prior_month AND c.seller_id = b.seller_id
)
SELECT prior_month, purchase_month, cohort, COUNT(*) AS seller_count,
       SUM(prior_gmv) AS prior_gmv, SUM(gmv) AS gmv, SUM(gmv - prior_gmv) AS delta_gmv
FROM labeled GROUP BY prior_month, purchase_month, cohort ORDER BY purchase_month, cohort;
