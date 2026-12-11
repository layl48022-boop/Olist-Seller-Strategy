"""Reconcile Phase 2 at the business grains and against accepted Phase 1 evidence."""

import csv
import json
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from statistics import median


RATE = Decimal("0.00000001")


def require(condition, context):
    if not condition:
        raise AssertionError(context)


def money(rows, field="gmv"):
    return sum((row[field] or Decimal(0) for row in rows), Decimal(0))


def grouped(rows, key):
    result = defaultdict(list)
    for row in rows:
        result[row[key]].append(row)
    return result


def rate(numerator, denominator):
    return (Decimal(numerator) / denominator).quantize(RATE, rounding=ROUND_HALF_UP) if denominator else None


def order_medians(source, months):
    seconds = defaultdict(list)
    with source.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            if row["order_status"] != "delivered" or not row["order_delivered_customer_date"]:
                continue
            purchased = datetime.fromisoformat(row["order_purchase_timestamp"])
            month = purchased.date().replace(day=1)
            signed = datetime.fromisoformat(row["order_delivered_customer_date"])
            if month in months and signed >= purchased:
                seconds[month].append(int((signed - purchased).total_seconds()))
    return {month: (len(values), rate(str(median(values)), 86400))
            for month, values in seconds.items()}


def validate(tables, accepted):
    result = {}
    trends = tables["platform_trends"]
    trend_by_month = {r["purchase_month"]: r for r in trends}
    period = tables["platform_period"][0]
    with (accepted / "platform_month.csv").open(encoding="utf-8-sig", newline="") as file:
        baseline = {date.fromisoformat(r["purchase_month"]): r for r in csv.DictReader(file)
                    if r["is_trend_candidate"] == "1"}
    require(len(trends) == len(baseline) == 18 and set(baseline) == set(trend_by_month), "18 approved calendar months")
    require(list(trend_by_month)[0] == date(2017, 2, 1) and list(trend_by_month)[-1] == date(2018, 7, 1),
            "Approved range ends")
    for row in trends:
        for key in ("gmv", "valid_order_count", "item_count", "active_seller_count", "aov",
                    "avg_item_price", "avg_seller_gmv", "gmv_mom", "order_count_mom", "active_seller_mom"):
            text = baseline[row["purchase_month"]][key]
            require(row[key] == (Decimal(text) if text else None), f"Accepted Phase 1: {row['purchase_month']} {key}")
        last_year = trend_by_month.get(row["purchase_month"].replace(year=row["purchase_month"].year - 1))
        expected = rate(row["gmv"] - last_year["gmv"], last_year["gmv"]) if last_year else None
        require(row["gmv_yoy"] == expected, f"Calendar YoY: {row['purchase_month']}")
    require(trends[0]["gmv_mom"] is None and sum(r["gmv_yoy"] is not None for r in trends) == 6,
            "MoM and YoY boundaries")
    require(period["gmv"] == money(trends)
            and period["valid_order_count"] == sum(r["valid_order_count"] for r in trends)
            and period["item_count"] == sum(r["item_count"] for r in trends), "Period vs months")
    result["phase1_months_and_calendar_comparisons"] = "PASS"

    movements = defaultdict(list)
    for row in tables["seller_movements"]:
        movements[(row["pair_type"], row["purchase_month"])].append(row)
    heads = grouped(tables["previous_head_growth"], "purchase_month")
    for row in tables["growth_decomposition"]:
        pair = (row["pair_type"], row["purchase_month"])
        require(row["delta_gmv"] == row["order_scale"] + row["order_aov"]
                == row["seller_scale"] + row["seller_yield"]
                == money(movements[pair], "delta_gmv"), f"Three decomposition ties {pair}")
        require(row["order_scale"] == row["order_scale_sql"] and row["seller_scale"] == row["seller_scale_sql"],
                f"Independent SQL/Python symmetric contributions {pair}")
        require(row["delta_aov"] == row["aov_items_per_order"] + row["aov_item_price"], f"AOV remnant {pair}")
        if row["pair_type"] == "monthly":
            require(money(heads[row["purchase_month"]], "delta_gmv") == row["delta_gmv"], f"Prior head {pair}")
    require(len(tables["growth_decomposition"]) == 18, "17 adjacent pairs plus endpoints")
    result["growth_two_lenses_cohorts_head_and_price"] = "PASS"

    for table_name in ("category_month", "state_month"):
        for month, rows in grouped(tables[table_name], "purchase_month").items():
            require(money(rows) == trend_by_month[month]["gmv"], f"{table_name} money {month}")
            require(sum(r["valid_order_count"] for r in rows) >= trend_by_month[month]["valid_order_count"],
                    f"{table_name} order group membership {month}")
    categories = grouped(tables["category_period"], "period")
    require(money(categories["all_candidate"]) == period["gmv"], "Category across full candidate period")
    for rows in categories.values():
        require(all(r["gmv_share"] == rate(r["gmv"], money(rows)) for r in rows), "Category GMV share")
    for year in (2017, 2018):
        matched_gmv = money([row for row in trends if row["purchase_month"].year == year and 2 <= row["purchase_month"].month <= 7])
        require(money(categories[f"matched_{year}"]) == matched_gmv, f"Matched category GMV {year}")
    require(money(tables["category_growth"], "delta_gmv")
            == money(categories["matched_2018"]) - money(categories["matched_2017"]), "Category net growth")
    for rows in grouped(tables["state_trade"], "side").values():
        require(money(rows) == period["gmv"], "Seller/customer state GMV")
    by_side = grouped(tables["state_trade"], "side")
    require(sum(r["valid_order_count"] for r in by_side["customer"]) == period["valid_order_count"],
            "Customer-state orders map exactly once")
    trade_routes = tables["trade_routes"]
    require(money(trade_routes) == period["gmv"] and money(trade_routes, "freight_value") == money(trends, "freight_value"),
            "Trade route GMV and freight")
    result["category_region_route_money_and_order_grain"] = "PASS"

    sellers = tables["seller_distribution"]
    require(len(sellers) == period["active_seller_count"] and money(sellers) == period["gmv"], "Unique period merchants")
    require(len({r["seller_id"] for r in sellers}) == len(sellers), "Seller distinct")
    cumulative = Decimal(0)
    for rank, row in enumerate(sellers, 1):
        cumulative += row["gmv"]
        require(row["seller_rank"] == rank and row["cumulative_gmv"] == cumulative
                and row["cumulative_gmv_share"] == rate(cumulative, period["gmv"]), f"Seller cumulative {rank}")
    for head in tables["period_concentration"]:
        count = (len(sellers) * head["top_percent"] + 99) // 100
        require(head["seller_count"] == count and head["gmv"] == money(sellers[:count]), "Top cutoff rounding")
    for row in tables["monthly_concentration"]:
        t = trend_by_month[row["purchase_month"]]
        require(row["active_seller_count"] == t["active_seller_count"] and row["gmv"] == t["gmv"],
                "Month concentration denominator")
        require(0 <= row["top01_share"] <= row["top05_share"] <= row["top10_share"] <= row["top20_share"] <= 1,
                "Nested top shares")
    result["concentration_ranks_ceil_and_cumulative_gmv"] = "PASS"

    proof = json.loads((accepted / "phase1_run.json").read_text(encoding="utf-8"))
    quality_baseline = {date.fromisoformat(r["purchase_month"]): r
                        for r in proof["source_profile"]["platform_month_quality"]}
    medians = order_medians(accepted.parents[2] / "data/olist_orders_dataset.csv", trend_by_month)
    monthly_quality = tables["monthly_quality"]
    require({r["purchase_month"] for r in monthly_quality} == set(trend_by_month), "Monthly quality coverage")
    for row in monthly_quality:
        month = row["purchase_month"]
        for key in ("delivered_order_count", "single_seller_order_count", "delivery_duration_eligible_count",
                    "delivery_eligible_count", "delivery_late_count", "review_eligible_count", "low_review_count",
                    "handoff_eligible_count", "handoff_late_count"):
            require(row[key] == quality_baseline[month][key], f"Phase 1 CSV quality: {month} {key}")
        require((row["p50_sample_count"], row["delivery_p50_days"]) == medians[month], f"Raw CSV P50: {month}")
    group_quality = grouped(tables["grouped_quality"], "quality_group")
    for group in ("route", "head"):
        require(sum(r["applicable_order_count"] for r in group_quality[group])
                == sum(r["single_seller_order_count"] for r in monthly_quality), f"Single-seller scope: {group}")
        for key in ("handoff_late_count", "handoff_eligible_count"):
            require(sum(r[key] for r in group_quality[group]) == sum(r[key] for r in monthly_quality),
                    f"Quality pooled main numerator/denominator: {group} {key}")
    for row in monthly_quality + tables["grouped_quality"]:
        for numerator, denominator, field in (
            ("delivery_late_count", "delivery_eligible_count", "delivery_late_rate"),
            ("low_review_count", "review_eligible_count", "low_review_rate"),
            ("handoff_late_count", "handoff_eligible_count", "handoff_late_rate"),
        ):
            require(row[field] == rate(row[numerator], row[denominator]), f"Recalculated {field}")
    require(sum(r["applicable_order_count"] for r in group_quality["category"])
            == sum(r["applicable_order_count"] for r in group_quality["category_route"]), "Category scope and case mix")
    result["quality_counts_pooled_rates_and_independent_csv_p50"] = "PASS"
    return result
