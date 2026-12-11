-- result: platform_future_handoff
-- Run only after checking the frozen decision files. Cross-check the seller label aggregates.
-- Single-seller eligible orders are counted once globally, including future sellers unknown at T.
WITH snapshot AS (
    __ORDER_SNAPSHOT__
)
SELECT COUNT(handoff_late_earliest) AS handoff_n,
       COALESCE(SUM(handoff_late_earliest), 0) AS handoff_events
FROM snapshot
WHERE purchased_at >= @label_start AND purchased_at < @label_end
  AND completed_before_cutoff = 1 AND seller_count = 1;
