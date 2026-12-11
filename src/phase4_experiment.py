"""Plan a seller-randomized experiment from development summaries and design-effect scenarios."""

from collections import defaultdict
from math import ceil, sqrt
from statistics import NormalDist, fmean, pstdev

from src.phase3_features import ratio
from src.phase3_risk import quality_signals


def handoff_experiment_eligible(row):
    return row["tier"] == "B" and quality_signals(row)["independent_handoff_risk"] == 1


def experiment_baseline(development, labels):
    tag = {(str(r["as_of"]), r["seller_id"]): r for r in labels}
    period_rows = defaultdict(list)
    unique_sellers = set()
    for row in development:
        if handoff_experiment_eligible(row):
            day = str(row["as_of"])
            period_rows[day].append(tag[day, row["seller_id"]])
            unique_sellers.add(row["seller_id"])
    summary = []
    volumes = []
    for day, observed in sorted(period_rows.items()):
        sizes = [r["handoff_n"] for r in observed if r["handoff_n"] > 0]
        volumes.extend(sizes)
        total, late = sum(sizes), sum(row["handoff_events"] for row in observed)
        summary.append({"as_of": day, "eligible_seller_windows": len(observed), "distinct_sellers": len(observed),
                        "seller_windows_with_handoffs": len(sizes), "handoff_n": total, "handoff_events": late,
                        "historical_late_rate": ratio(late, total), "mean_orders_per_exposed_seller": ratio(total, len(sizes)),
                        "cluster_size_cv": ratio(pstdev(sizes), fmean(sizes))})
    eligible = sum(r["eligible_seller_windows"] for r in summary)
    n, late = sum(volumes), sum(r["handoff_events"] for r in summary)
    summary.append({"as_of": "development_pooled", "eligible_seller_windows": eligible, "distinct_sellers": len(unique_sellers),
                    "seller_windows_with_handoffs": len(volumes), "handoff_n": n, "handoff_events": late,
                    "historical_late_rate": ratio(late, n), "mean_orders_per_exposed_seller": ratio(n, len(volumes)),
                    "cluster_size_cv": ratio(pstdev(volumes), fmean(volumes))})
    return summary


def required_per_arm(p0, absolute_drop, alpha, power):
    p1 = p0 - absolute_drop
    if not 0 < p1 < p0 < 1:
        raise ValueError("MDE must give a valid baseline and treated rate.")
    z_alpha = NormalDist().inv_cdf(1 - alpha / 2)
    z_power = NormalDist().inv_cdf(power)
    average = (p0 + p1) / 2
    within = p0 * (1 - p0) + p1 * (1 - p1)
    return ceil((z_alpha * sqrt(2 * average * (1 - average)) + z_power * sqrt(within)) ** 2 / absolute_drop ** 2)


def experiment_tables(development, labels, holdout, policy):
    baseline = experiment_baseline(development, labels)
    pooled = baseline[-1]
    p0 = pooled["handoff_events"] / pooled["handoff_n"]
    exposed = pooled["seller_windows_with_handoffs"] / pooled["eligible_seller_windows"]
    available = sum(handoff_experiment_eligible(row) for row in holdout)
    spec = policy["experiment"]
    rows = []
    for days in spec["windows_days"]:
        cluster_size = pooled["mean_orders_per_exposed_seller"] * days / 30
        cv = pooled["cluster_size_cv"]
        for absolute_drop in spec["mde"]:
            orders = required_per_arm(p0, absolute_drop, spec["alpha"], spec["power"])
            for rho in spec["rho"]:
                design_effect = 1 + ((1 + cv ** 2) * cluster_size - 1) * rho
                analyzed_per_arm = ceil(orders * design_effect / cluster_size)
                assigned_per_arm = ceil(analyzed_per_arm / (exposed * (1 - spec["attrition_reserve"])))
                rows.append({
                    "historical_baseline_late_rate": ratio(pooled["handoff_events"], pooled["handoff_n"]),
                    "mde_absolute": absolute_drop, "assumed_icc": rho, "alpha_two_sided": spec["alpha"],
                    "power": spec["power"], "active_exposure_days": days,
                    "assumed_orders_per_exposed_seller": round(cluster_size, 8), "historical_cluster_size_cv": cv,
                    "historical_exposed_share": round(exposed, 8), "assumed_extra_attrition": spec["attrition_reserve"],
                    "independent_orders_per_arm": orders, "cluster_design_effect": round(design_effect, 8),
                    "exposed_sellers_per_arm": analyzed_per_arm, "randomized_sellers_per_arm": assigned_per_arm,
                    "randomized_sellers_total": 2 * assigned_per_arm, "reference_holdout_eligible_sellers": available,
                    "reference_pool_meets_count": int(available >= 2 * assigned_per_arm),
                })
    return {"experiment_development_baseline": baseline, "experiment_sample_size_sensitivity": rows}
