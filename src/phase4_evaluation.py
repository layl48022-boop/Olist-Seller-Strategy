"""Freeze merchant choices from history and evaluate them against mature outcomes."""

from collections import Counter, defaultdict
from hashlib import sha256
import math
from random import Random
from statistics import fmean

from src.phase3_features import cents, ratio

LABEL_STATES = ("no_observed_purchases", "no_eligible_handoff", "insufficient_handoff", "evaluable")
TOTAL_FIELDS = (
    "historical_gmv_cents", "historical_late_orders", "future_eligible_handoffs", "future_late_orders",
    "confirmed_hits", "evaluable", *LABEL_STATES[:3],
)


def candidate_pools(rows):
    pools = {"dual": [], "handoff": [], "high_value_risk": []}
    for row in rows:
        minimum = row["quality_minimum"]
        if row["w90_handoff_n"] < minimum:
            continue
        gap = max(0.0, row["handoff_wilson_low"] - row["handoff_benchmark"])
        member = {
            "as_of": str(row["as_of"]), "seller_id": row["seller_id"], "tier": row["tier"],
            "main_category": row["main_category"], "peer_key": row["peer_key"], "quality_minimum": minimum,
            "historical_gmv_cents": cents(row["w90_gmv"]), "historical_orders": row["w90_orders"],
            "historical_handoff_n": row["w90_handoff_n"], "historical_late_orders": row["w90_handoff_events"],
            "historical_review_n": row["w90_review_n"], "handoff_benchmark": row["handoff_benchmark"],
            "handoff_wilson_low": row["handoff_wilson_low"], "value_is_high": row["value_is_high"],
            "raw_handoff": row["w90_handoff_rate"], "handoff_wilson": gap,
            "combined_wilson": row["risk_signal_score"], "historical_gmv": cents(row["w90_gmv"]),
            "excess_risk_volume": row["w90_handoff_n"] * gap,
        }
        pools["handoff"].append(member)
        if row["w90_review_n"] >= minimum:
            pools["dual"].append(member)
        if row["tier"] == "B":
            pools["high_value_risk"].append(member)
    return pools


def budget_plan(size, spec):
    fixed = [(f"top_{n}", "fixed", n, min(size, n)) for n in spec["fixed"]]
    proportional = [(f"pct_{p}", "percent", p, min(size, (size * p + 99) // 100)) for p in spec["percent"]]
    return fixed + proportional


def random_order(ids, seed, as_of, pool, replicate):
    key = f"{seed}|{as_of}|{pool}|{replicate}".encode("ascii")
    value = int.from_bytes(sha256(key).digest()[:8], "big")
    shuffled = list(ids)
    Random(value).shuffle(shuffled)
    return shuffled


def freeze_decisions(historical, policy):
    """Generate full ranks and nested shortlists without future fields or a database handle."""
    output = {name: [] for name in (
        "candidate_pools", "frozen_ranks", "frozen_budget_spec", "frozen_operational_lists", "frozen_random_ranks",
    )}
    for as_of, rows in historical.items():
        for pool, members in candidate_pools(rows).items():
            members.sort(key=lambda row: row["seller_id"])
            ids = [row["seller_id"] for row in members]
            context = {"as_of": as_of, "pool": pool}
            output["candidate_pools"].extend({**context, **row} for row in members)
            budgets = budget_plan(len(members), policy["budgets"])
            for budget, kind, amount, k in budgets:
                output["frozen_budget_spec"].append({**context, "budget": budget, "budget_kind": kind,
                                                     "requested": amount, "pool_size": len(ids), "k": k})
            for method in policy["methods"]:
                if method == "random" or method in policy["unavailable_methods"].get(pool, []):
                    continue
                ranked = sorted(members, key=lambda row: (-row[method], row["seller_id"]))
                rank_rows = [
                    {**context, "method": method, "rank": rank, "seller_id": row["seller_id"], "score": row[method]}
                    for rank, row in enumerate(ranked, 1)
                ]
                output["frozen_ranks"].extend(rank_rows)
                for budget, _, _, k in budgets:
                    output["frozen_operational_lists"].extend({
                        **context, "method": method, "budget": budget, "k": k,
                        "rank": r["rank"], "seller_id": r["seller_id"],
                    } for r in rank_rows[:k])
            for replicate in range(policy["random"]["repeats"]):
                ordering = random_order(ids, policy["random"]["seed"], as_of, pool, replicate)
                output["frozen_random_ranks"].extend({
                    **context, "replicate": replicate, "rank": rank, "seller_id": seller_id,
                } for rank, seller_id in enumerate(ordering, 1))
    return output


def counts_for(row):
    state = row["label_state"]
    return (
        row["historical_gmv_cents"], row["historical_late_orders"], row["handoff_n"], row["handoff_events"],
        int(row["high_future_handoff_risk"] == 1), int(state == "evaluable"),
        *(int(state == reason) for reason in LABEL_STATES[:3]),
    )


def estimate_metrics(selected, pool, platform_lates, k):
    row = dict(zip(TOTAL_FIELDS, selected, strict=True))
    gmv, old_lates, future_n, future_lates, hits, evaluable = selected[:6]
    row.update({
        "selected_sellers": k,
        "selected_unevaluable": k - evaluable,
        "selected_evaluable_rate": ratio(evaluable, k),
        "historical_gmv_coverage": ratio(gmv, pool[0]),
        "historical_risk_order_coverage": ratio(old_lates, pool[1]),
        "confirmed_high_risk_seller_coverage": ratio(hits, pool[4]),
        "future_eligible_handoff_coverage_pool": ratio(future_n, pool[2]),
        "future_late_order_coverage_pool": ratio(future_lates, pool[3]),
        "future_late_order_coverage_platform": ratio(future_lates, platform_lates),
        "precision_among_evaluable": ratio(hits, evaluable),
        "confirmed_hits_over_selected": ratio(hits, k),
        "future_late_orders_per_slot": ratio(future_lates, k),
    })
    return row


def budget_metrics(ranks, seller_totals, budgets, pool, platform_lates):
    """Calculate all nested budget metrics from one sweep through the frozen rank."""
    needed = {row["k"] for row in budgets}
    running = (0,) * len(TOTAL_FIELDS)
    prefix = {0: running}
    for rank, seller in enumerate(ranks, 1):
        if rank > max(needed):
            break
        running = tuple(a + b for a, b in zip(running, seller_totals[seller], strict=True))
        if rank in needed:
            prefix[rank] = running
    return [estimate_metrics(prefix[budget["k"]], pool, platform_lates, budget["k"]) for budget in budgets]


def empirical_percentile(values, percentile):
    ordered = sorted(values)
    index = (len(ordered) - 1) * percentile / 100
    left = math.floor(index)
    return ordered[left] + (ordered[math.ceil(index)] - ordered[left]) * (index - left)


def evaluate(frozen, labels, platform, policy):
    by_label = {(str(row["as_of"]), row["seller_id"]): row for row in labels}
    if len(by_label) != len(labels):
        raise ValueError("Future labels must be unique by cutoff and seller.")
    evidence, audits, result, replicates, intervals = [], [], [], [], []
    groups = defaultdict(list)
    for row in frozen["candidate_pools"]:
        label = by_label[row["as_of"], row["seller_id"]]
        joined = {**row, **label, "as_of": row["as_of"]}
        evidence.append(joined)
        groups[row["as_of"], row["pool"]].append(joined)

    budget_groups, ranks_by_method, ranks_by_rep = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in frozen["frozen_budget_spec"]:
        budget_groups[row["as_of"], row["pool"]].append(row)
    for row in frozen["frozen_ranks"]:
        ranks_by_method[row["as_of"], row["pool"], row["method"]].append(row["seller_id"])
    for row in frozen["frozen_random_ranks"]:
        ranks_by_rep[row["as_of"], row["pool"], row["replicate"]].append(row["seller_id"])

    for (day, group), members in groups.items():
        by_seller = {r["seller_id"]: counts_for(r) for r in members}
        denominator = tuple(map(sum, zip(*by_seller.values(), strict=True)))
        overview = {"as_of": day, "pool": group, "pool_sellers": len(members),
                    **{f"pool_{name}": total for name, total in zip(TOTAL_FIELDS, denominator, strict=True)},
                    "platform_future_eligible_handoffs": platform[day]["handoff_n"],
                    "platform_future_late_orders": platform[day]["handoff_events"]}
        audits.append(overview)
        budgets = budget_groups[day, group]

        def for_ranks(ids):
            return zip(budgets, budget_metrics(ids, by_seller, budgets, denominator,
                                               platform[day]["handoff_events"]), strict=True)

        for method in policy["methods"]:
            ranks = ranks_by_method.get((day, group, method))
            if ranks:
                result.extend({**overview, "method": method, "budget": budget["budget"], **numbers}
                              for budget, numbers in for_ranks(ranks))
        per_budget = defaultdict(list)
        for rep in range(policy["random"]["repeats"]):
            ranks = ranks_by_rep[day, group, rep]
            for budget, numbers in for_ranks(ranks):
                per_budget[budget["budget"]].append(numbers)
                replicates.append({"as_of": day, "pool": group, "budget": budget["budget"], "replicate": rep, **numbers})
        lower, upper = policy["random"]["interval_percentiles"]
        for budget_name, draws in per_budget.items():
            mean = {}
            for field in draws[0]:
                values = [draw[field] for draw in draws if draw[field] is not None]
                mean[field] = round(fmean(values), 8) if values else None
                intervals.append({
                    "as_of": day, "pool": group, "budget": budget_name, "metric": field,
                    "replicates": len(draws), "non_null_replicates": len(values), "mean": mean[field],
                    "p05": round(empirical_percentile(values, lower), 8) if values else None,
                    "p95": round(empirical_percentile(values, upper), 8) if values else None,
                })
            result.append({**overview, "method": "random", "budget": budget_name, **mean})
    return {
        "candidate_pool_outcomes": audits, "candidate_label_evidence": evidence, "strategy_evaluation": result,
        "random_replicate_metrics": replicates, "random_uncertainty": intervals,
    }


def marginal_coverage(evaluation, policy):
    groups = defaultdict(list)
    fixed = {f"top_{x}" for x in policy["budgets"]["fixed"]}
    for row in evaluation:
        if row["budget"] in fixed:
            groups[row["as_of"], row["pool"], row["method"]].append(row)
    result = []
    for rows in groups.values():
        old_k = old_events = 0
        for row in sorted(rows, key=lambda r: int(r["budget"].split("_")[1])):
            n, events = row["selected_sellers"], row["future_late_orders"]
            result.append({k: row[k] for k in ("as_of", "pool", "method", "budget")} | {
                "previous_slots": old_k, "slots": n, "additional_slots": n - old_k, "future_late_orders": events,
                "additional_future_late_orders": round(events - old_events, 8),
                "events_per_additional_slot": ratio(events - old_events, n - old_k),
            })
            old_k, old_events = n, events
    return result


def summarize_label_states(labels, history, platform, observed):
    rows = []
    for day, sellers in history.items():
        target = [row for row in labels if str(row["as_of"]) == day]
        states = Counter(r["label_state"] for r in target)
        matches = {row["seller_id"] for row in sellers}
        new_sellers = [row for row in observed[day] if row["seller_id"] not in matches]
        rows.append({
            "as_of": day, "historically_known_sellers": len(sellers),
            **{state: states[state] for state in LABEL_STATES},
            "confirmed_high_risk": sum(row["high_future_handoff_risk"] == 1 for row in target),
            "evaluable_non_high_risk": sum(row["high_future_handoff_risk"] == 0 for row in target),
            "known_sellers_future_handoff_n": sum(row["handoff_n"] for row in target),
            "known_sellers_future_handoff_events": sum(row["handoff_events"] for row in target),
            "newly_observed_future_sellers": len(new_sellers),
            "newly_observed_future_handoff_n": sum(int(row["handoff_n"]) for row in new_sellers),
            "newly_observed_future_handoff_events": sum(int(row["handoff_events"]) for row in new_sellers),
            "platform_future_handoff_n": platform[day]["handoff_n"],
            "platform_future_handoff_events": platform[day]["handoff_events"],
        })
    return rows
