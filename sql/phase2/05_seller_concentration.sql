-- result: seller_distribution
WITH totals AS (
    SELECT s.seller_id, SUM(s.gmv) AS gmv, SUM(s.valid_order_count) AS order_count,
           COUNT(*) AS active_month_count
    FROM seller_month AS s JOIN month_calendar AS c USING (purchase_month)
    WHERE c.is_trend_candidate = 1
    GROUP BY s.seller_id
), ranked AS (
    SELECT totals.*, ROW_NUMBER() OVER (ORDER BY gmv DESC, seller_id) AS seller_rank,
           COUNT(*) OVER () AS active_seller_count, SUM(gmv) OVER () AS total_gmv,
           SUM(gmv) OVER (ORDER BY gmv DESC, seller_id ROWS UNBOUNDED PRECEDING) AS cumulative_gmv
    FROM totals
)
SELECT ranked.*,
       CAST(CAST(cumulative_gmv AS DECIMAL(44,20)) / NULLIF(total_gmv, 0) AS DECIMAL(24,8)) AS cumulative_gmv_share,
       CAST(CAST(seller_rank AS DECIMAL(44,20)) / NULLIF(active_seller_count, 0) AS DECIMAL(24,8)) AS cumulative_seller_share
FROM ranked ORDER BY seller_rank;

-- result: monthly_concentration
SELECT s.purchase_month, MAX(s.active_seller_count) AS active_seller_count,
       MAX(s.monthly_gmv) AS gmv,
       SUM(CASE WHEN s.seller_rank <= CEIL(s.active_seller_count * 0.01) THEN s.gmv ELSE 0 END) AS top01_gmv,
       SUM(CASE WHEN s.seller_rank <= CEIL(s.active_seller_count * 0.05) THEN s.gmv ELSE 0 END) AS top05_gmv,
       SUM(CASE WHEN s.seller_rank <= CEIL(s.active_seller_count * 0.10) THEN s.gmv ELSE 0 END) AS top10_gmv,
       SUM(CASE WHEN s.seller_rank <= CEIL(s.active_seller_count * 0.20) THEN s.gmv ELSE 0 END) AS top20_gmv
FROM seller_concentration_month AS s JOIN month_calendar AS c USING (purchase_month)
WHERE c.is_trend_candidate = 1
GROUP BY s.purchase_month ORDER BY s.purchase_month;
