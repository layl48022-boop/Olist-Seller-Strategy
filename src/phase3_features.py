"""Create separate descriptive and point-in-time merchant portraits."""

from collections import Counter
from datetime import timedelta
from decimal import Decimal

import pandas as pd


def frame(rows):
    return pd.DataFrame.from_records(rows)


def ratio(num, den):
    return round(float(num) / float(den), 8) if den else None


def cents(value):
    return int(Decimal(value) * 100) if pd.notna(value) else 0


def brl(value):
    return Decimal(int(value)).scaleb(-2)


def prepare_orders(rows):
    orders = frame(rows)
    orders["purchased_at"] = pd.to_datetime(orders["purchased_at"])
    orders["purchase_month"] = pd.to_datetime(orders["purchase_month"])
    orders["gmv_cents"] = orders["gmv"].map(cents)
    return orders


def structure(items, trades):
    selected = items.merge(trades[["seller_id", "order_id"]], on=["seller_id", "order_id"], validate="many_to_one")
    selected = selected.assign(cross_cents=selected["gmv_cents"].where(
        (selected["customer_state"] != selected["seller_state"])
        & selected["customer_state"].ne("[unknown]") & selected["seller_state"].ne("[unknown]"), 0))
    sizes = selected.groupby("seller_id").agg(
        product_count=("product_id", "nunique"), category_count=("category", "nunique"),
        cross_cents=("cross_cents", "sum"), trade_cents=("gmv_cents", "sum"))
    output = sizes.to_dict("index")
    for attribute, alias in (("category", "main_category"), ("customer_state", "main_customer_state"),
                             ("seller_state", "seller_state")):
        ranked = (selected.groupby(["seller_id", attribute], as_index=False)["gmv_cents"].sum()
                  .sort_values(["seller_id", "gmv_cents", attribute], ascending=[True, False, True])
                  .drop_duplicates("seller_id"))
        for seller, name, value in ranked.itertuples(index=False, name=None):
            output[seller][alias] = name
            if attribute == "category":
                output[seller]["main_category_share"] = ratio(value, output[seller]["trade_cents"])
    for row in output.values():
        row["cross_state_gmv_share"] = ratio(row.pop("cross_cents"), row.pop("trade_cents"))
    return output


def business_totals(rows):
    return rows.groupby("seller_id").agg(
        gmv_cents=("gmv_cents", "sum"), orders=("order_id", "size"), items=("valid_items", "sum"))


def quality_totals(rows):
    sales = rows.groupby("seller_id")
    out = sales.agg(
        quality_orders=("quality_scope", "sum"),
        delivery_n=("delivery_seconds", "count"), delivery_seconds=("delivery_seconds", "sum"),
        late_n=("delivered_late", "count"), late_events=("delivered_late", "sum"),
        handoff_n=("handoff_late", "count"), handoff_events=("handoff_late", "sum"),
        review_n=("review_score", "count"), review_points=("review_score", "sum"),
        low_review_events=("low_review", "sum"),
    )
    if not rows.empty:
        durations = sales["delivery_seconds"].quantile([0.5, 0.9]).unstack()
        out = out.join(durations.rename(columns={0.5: "p50", 0.9: "p90"}))
    return out.to_dict("index")


def describe_sellers(orders, items, cutoff, windows, mode):
    cutoff = pd.Timestamp(cutoff)
    trade = orders.loc[orders["completed"].eq(1)].copy()
    if len(trade) != len(trade.drop_duplicates(["seller_id", "order_id"])):
        raise AssertionError("Merchant/order key")
    dates = trade.groupby("seller_id").agg(
        first=("purchased_at", "min"), last=("purchased_at", "max"),
        observed_active_months=("purchase_month", "nunique"))
    full = business_totals(trade).to_dict("index")
    last_three = cutoff - pd.DateOffset(months=3)
    active_months = trade.groupby("seller_id")["purchase_month"].agg(lambda months: set(months))
    recent = trade.loc[trade["purchased_at"] >= cutoff - timedelta(days=90)]
    composition = structure(items, recent)
    buckets = {}
    for w in windows:
        start, prior_start = cutoff - timedelta(days=w), cutoff - timedelta(days=2 * w)
        now = trade.loc[trade["purchased_at"] >= start]
        prior = trade.loc[trade["purchased_at"].between(prior_start, start, inclusive="left")]
        active = orders.loc[orders["purchased_at"] >= start].groupby("seller_id")["independent_handoff_late"]
        audit = active.agg(["count", "sum"]).to_dict("index")
        buckets[w] = (business_totals(now).to_dict("index"), business_totals(prior).to_dict("index"),
                      quality_totals(now), audit)
    fields = ("quality_orders", "delivery_n", "late_n", "late_events", "handoff_n", "handoff_events",
              "review_n", "review_points", "low_review_events")
    records = []
    for seller, dates_row in dates.iterrows():
        first, last = dates_row["first"], dates_row["last"]
        months = active_months[seller]
        consecutive = 0
        while cutoff - pd.DateOffset(months=consecutive + 1) in months:
            consecutive += 1
        close_count = sum(last_three <= month < cutoff for month in months)
        row = {"seller_id": seller, "as_of": cutoff.date(), "portrait_type": mode,
               "first_observed_purchase": first, "last_observed_purchase": last,
               "days_since_last_purchase": (cutoff.date() - last.date()).days,
               "observed_active_months": int(dates_row["observed_active_months"]),
               "total_observed_orders": full[seller]["orders"],
               "total_observed_gmv": brl(full[seller]["gmv_cents"]),
               "consecutive_closed_months": consecutive, "active_last_three": close_count,
               "recent_active_month_share": ratio(close_count, 3),
               "static_fields_assumed": int(mode == "asof")}
        row.update({"product_count": 0, "category_count": 0, "main_category": "[no_recent_trade]",
                    "main_category_share": None, "main_customer_state": None,
                    "seller_state": None, "cross_state_gmv_share": None})
        row.update(composition.get(seller, {}))
        for window, (current, prior, quality, seen) in buckets.items():
            prefix = f"w{window}_"
            t, p, q, audit = (data.get(seller, {}) for data in (current, prior, quality, seen))
            n, old_n = int(t.get("orders", 0)), int(p.get("orders", 0))
            amount, old_amount = t.get("gmv_cents", 0), p.get("gmv_cents", 0)
            item_count = int(t.get("items", 0))
            metrics = {"window_start": (cutoff - timedelta(days=window)).date(),
                       "prior_window_start": (cutoff - timedelta(days=2 * window)).date(),
                       "gmv": brl(amount), "orders": n, "items": item_count,
                       "aov": ratio(brl(amount), n), "avg_item_price": ratio(brl(amount), item_count),
                       "prior_gmv": brl(old_amount), "prior_orders": old_n,
                       "gmv_change": brl(amount-old_amount), "gmv_growth": ratio(amount-old_amount, old_amount),
                       "order_growth": ratio(n-old_n, old_n)}
            metrics.update({key: int(q.get(key, 0)) for key in fields})
            metrics.update({"average_delivery_days": ratio(q.get("delivery_seconds", 0), q.get("delivery_n", 0)*86400),
                            "delivery_p50_days": ratio(q["p50"], 86400) if pd.notna(q.get("p50")) else None,
                            "delivery_p90_days": ratio(q["p90"], 86400) if pd.notna(q.get("p90")) else None,
                            "delivery_late_rate": ratio(q.get("late_events", 0), q.get("late_n", 0)),
                            "handoff_rate": ratio(q.get("handoff_events", 0), q.get("handoff_n", 0)),
                            "average_review": ratio(q.get("review_points", 0), q.get("review_n", 0)),
                            "low_review_rate": ratio(q.get("low_review_events", 0), q.get("review_n", 0)),
                            "review_coverage": ratio(q.get("review_n", 0), q.get("quality_orders", 0)),
                            "visible_independent_handoff_n": int(audit.get("count", 0)),
                            "visible_independent_handoff_events": int(audit.get("sum", 0))})
            row.update({prefix + key: value for key, value in metrics.items()})
        row["monthly_order_frequency_90d"] = ratio(row["w90_orders"], 3)
        if first >= cutoff - timedelta(days=30):
            state = "first_observed_recent"
        elif not row["w30_orders"]:
            state = "no_recent_trade"
        elif not row["w30_prior_orders"]:
            state = "observed_again"
        elif consecutive >= 3:
            state = "sustained"
        else:
            state = "intermittent"
        row["lifecycle_state"] = state
        records.append(row)
    return records


def cohorts(trade, first_dates, coverage_start, coverage_end):
    anchor = pd.Timestamp(coverage_end)
    repeat, active = [], []
    first_map = {row["seller_id"]: pd.Timestamp(row["first_purchase"]) for row in first_dates}
    for seller, group in trade.groupby("seller_id"):
        ordered = group.sort_values(["purchased_at", "order_id"])
        first = first_map[seller]
        if first != ordered["purchased_at"].iloc[0]:
            raise AssertionError("First trade differs from independent SQL")
        if first < pd.Timestamp(coverage_start):
            continue
        cohort = first.to_period("M")
        following = ordered.iloc[1:]["purchased_at"]
        for days in (30, 60, 90):
            end = first + timedelta(days=days)
            if end > anchor:
                continue
            prior = first + timedelta(days=days-30)
            observed = (following < end)
            repeat.append({"cohort": str(cohort), "days": days, "seller_id": seller,
                           "repeat_by_day": int(observed.any()),
                           "active_in_last_30_days": int((observed & following.ge(prior)).any()),
                           "cum_orders": int(ordered["purchased_at"].lt(end).sum()),
                           "cum_cents": int(ordered.loc[ordered["purchased_at"] < end, "gmv_cents"].sum())})
        for age in range(12):
            start = (cohort+age).start_time
            end = (cohort+age+1).start_time
            if end > anchor:
                break
            month_rows = ordered.loc[ordered["purchased_at"].between(start, end, inclusive="left")]
            cumulative = ordered.loc[ordered["purchased_at"] < end, "gmv_cents"].sum()
            active.append({"cohort": str(cohort), "age_month": age, "seller_id": seller,
                           "active": int(not month_rows.empty), "orders": len(month_rows),
                           "month_gmv": brl(month_rows["gmv_cents"].sum()), "cum_gmv": brl(cumulative)})
    daily = frame(repeat).groupby(["cohort", "days"], as_index=False).agg(
        eligible_sellers=("seller_id", "size"), repeat_sellers=("repeat_by_day", "sum"),
        interval_active_sellers=("active_in_last_30_days", "sum"), cum_orders=("cum_orders", "sum"),
        cum_cents=("cum_cents", "sum"))
    daily["repeat_rate"] = daily["repeat_sellers"] / daily["eligible_sellers"]
    daily["interval_active_rate"] = daily["interval_active_sellers"] / daily["eligible_sellers"]
    daily["avg_cum_orders"] = daily["cum_orders"] / daily["eligible_sellers"]
    daily["cum_gmv"] = daily.pop("cum_cents").map(brl)
    months = frame(active).groupby(["cohort", "age_month"], as_index=False).agg(
        eligible_sellers=("seller_id", "size"), active_sellers=("active", "sum"), orders=("orders", "sum"),
        month_gmv=("month_gmv", "sum"), cum_gmv=("cum_gmv", "sum"))
    months["active_rate"] = months["active_sellers"]/months["eligible_sellers"]
    months["avg_cum_gmv"] = [ratio(a,n) for a,n in zip(months["cum_gmv"],months["eligible_sellers"])]
    return daily.to_dict("records"), months.to_dict("records"), repeat
