-- result: seller_first_trade
-- First observed delivered purchase across the source; the reporting cohort adds coverage rules.
SELECT seller_id, MIN(order_purchase_timestamp) AS first_purchase,
       MAX(order_purchase_timestamp) AS last_purchase, COUNT(*) AS observed_orders,
       COUNT(DISTINCT purchase_month) AS observed_active_months
FROM seller_order
WHERE order_status='delivered' AND order_purchase_timestamp < '2018-08-01'
GROUP BY seller_id ORDER BY seller_id;

-- result: seller_month_may_july
SELECT seller_id, purchase_month, gmv, valid_order_count, item_count
FROM seller_month WHERE purchase_month BETWEEN '2018-05-01' AND '2018-07-01'
ORDER BY purchase_month,seller_id;
