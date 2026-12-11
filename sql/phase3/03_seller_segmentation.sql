-- result: seller_trade_value_anchor
-- Comparable-window descriptive ranks used only to contextualize fulfillment, never fit thresholds.
WITH sales AS (
    SELECT s.seller_id, SUM(s.gmv) AS period_gmv, SUM(s.valid_order_count) AS period_orders
    FROM seller_month s JOIN month_calendar c USING(purchase_month)
    WHERE c.is_trend_candidate=1 GROUP BY s.seller_id
), ranked AS (
    SELECT sales.*, ROW_NUMBER() OVER(ORDER BY period_gmv DESC,seller_id) AS seller_rank,
           COUNT(*) OVER() AS active_sellers,
           NTILE(4) OVER(ORDER BY period_gmv,seller_id) AS size_quartile
    FROM sales
)
SELECT ranked.*, seller_rank <= CEIL(active_sellers*0.10) AS period_head
FROM ranked ORDER BY seller_rank;
