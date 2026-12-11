-- result: review_timing
-- Signature-equal answers belong to at_or_after. Separate timing variants can overlap by order.
WITH reviews AS (
   SELECT r.order_id,r.review_score,r.source_row,
          CASE WHEN r.review_available_at >= o.delivered_available_at
               THEN 'at_or_after' ELSE 'before' END AS review_timing,
          r.review_available_at,r.review_creation_date,r.review_id
   FROM quality_review_candidates r
   JOIN fact_orders o USING(order_id) JOIN month_calendar c USING(purchase_month)
   WHERE c.is_trend_candidate=1 AND o.delivered_available_at IS NOT NULL
), ranked AS (
   SELECT reviews.*,ROW_NUMBER() OVER(
       PARTITION BY order_id, review_timing
       ORDER BY review_available_at DESC,review_creation_date DESC,review_id DESC,source_row DESC
   ) AS choice
   FROM reviews
)
SELECT order_id,review_timing,review_score,source_row,review_available_at
FROM ranked WHERE choice=1 ORDER BY order_id,review_timing;
