"""Check Phase 3 business grains and fixed date rules against accepted Phase 2."""

import csv
from datetime import date,timedelta
from decimal import Decimal
import math


def require(condition,message):
    if not condition:
        raise AssertionError(message)


def close(a,b,eps=1e-6):
    return math.isclose(float(a),float(b),rel_tol=0,abs_tol=eps)


def load(path):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))


def validate(data,delivered,project,cfg):
    base=project/"data/processed/phase2"
    checks={}
    p2_quality=load(base/"monthly_quality.csv")
    p2_routes={r["segment"]:r for r in load(base/"grouped_quality.csv") if r["quality_group"]=="route"}
    diagnosis=data["fulfillment_groups"]
    require(delivered["order_id"].is_unique,"Fulfillment is order-grain.")
    for row in diagnosis:
        if row["triple_n"]:
            require(close(row["pre_mean"]+row["post_mean"],row["total_mean"]), "Means separate on identical sample.")
        for event,n in (("late_events","late_n"),("handoff_events","handoff_n"),("low_review_events","review_n")):
            require(0<=row[event]<=row[n]<=row["orders"], "Valid denominator on each group.")
    valid_triples=delivered.dropna(subset=["pre_seconds","post_seconds"])
    require((valid_triples["pre_seconds"]+valid_triples["post_seconds"]==valid_triples["delivery_seconds"]).all(),
            "Order-level additive duration.")
    by_month={r["key"]:r for r in diagnosis if r["grouping"]=="monthly"}
    for row in p2_quality:
        month=by_month[row["purchase_month"][:7]]
        for old,new in (("delivered_order_count","orders"),("delivery_late_count","late_events"),
                        ("delivery_eligible_count","late_n"),("handoff_eligible_count","handoff_n"),
                        ("handoff_late_count","handoff_events"),("review_eligible_count","review_n"),
                        ("low_review_count","low_review_events")):
            require(int(row[old])==month[new],f"Phase 2 month tieout {row['purchase_month']} {old}")
    for row in diagnosis:
        if row["grouping"]=="route" and row["key"] in ("cross","within"):
            baseline=p2_routes[row["key"]+"_state"]
            require(row["orders"]==int(baseline["applicable_order_count"])
                    and close(row["delivery_p50"],baseline["delivery_p50_days"]), "Phase 2 route P50 and sample")
    for group in data["review_associations"]:
        require(0<=group["low_events"]<=group["review_n"]<=group["orders"],"Review representative uniqueness")
    for a,b in { (r["before"],r["after"]) for r in data["late_episode_decomposition"]}:
        net=100*(by_month[b]["late_events"]/by_month[b]["late_n"]-by_month[a]["late_events"]/by_month[a]["late_n"])
        for dimension in ("size","category","route"):
            part=[r for r in data["late_episode_decomposition"] if (r["before"],r["after"],r["dimension"])==(a,b,dimension)]
            require(close(sum(r["mix_pp"]+r["within_pp"] for r in part),net),"Quality mix decomposition tieout")
    checks["phase2_fulfillment_grain_denominators_medians_and_nodes"]="PASS"

    c=cfg["scope"]
    final_day=date.fromisoformat(c["description_end"])
    snapshots=data["seller_asof_features"]
    desc=data["seller_history_profile"]
    require(len({r["seller_id"] for r in desc})==len(desc),"One descriptive row per seller.")
    require(len({(r["seller_id"],r["as_of"]) for r in snapshots})==len(snapshots),"One row per snapshot.")
    require({r["portrait_type"] for r in desc}=={"descriptive"}
            and {r["portrait_type"] for r in snapshots}=={"asof"}, "No descriptive leakage into as-of.")
    require(all(not any(val for key,val in r.items() if key.startswith("non_strict") or key=="completion_without_signature")
                for r in data["snapshot_visibility_checks"]),"As-of event must be < T.")
    dates=cfg["development"]+cfg["validation"]+[cfg["candidate_snapshot"]]
    require({str(r["as_of"]) for r in snapshots}==set(dates),"As-of cutoffs fixed.")
    for row in snapshots:
        require(row["last_observed_purchase"].date()<row["as_of"],"No purchase on cutoff date.")
        for w in cfg["lookback_days"]:
            prefix=f"w{w}_"
            require((row[prefix+"prior_gmv"]!=0) or row[prefix+"gmv_growth"] is None,"No division by zero growth.")
    checks["strict_visibility_one_seller_cutoff_and_null_policy"]="PASS"

    seen={r["seller_id"]:r for r in desc}
    for evidence in data["cohort_day_seller_evidence"]:
        row=seen[evidence["seller_id"]]
        require(row["first_observed_purchase"].date()+timedelta(days=evidence["days"])<=final_day,"Mature cohort")
    for row in data["cohort_by_month"]:
        require(0<=row["active_sellers"]<=row["eligible_sellers"],"Cohort membership")
        if row["age_month"]==0:
            require(row["active_sellers"]==row["eligible_sellers"],"Cohort month zero")
    p2_growth={r["purchase_month"][:7]:Decimal(r["delta_gmv"]) for r in load(base/"growth_decomposition.csv")
               if r["pair_type"]=="monthly"}
    for month in ("2018-06","2018-07"):
        selected=[r for r in data["seller_productivity_cohorts"] if r["month"]==month]
        require(sum(r["delta_gmv"] for r in selected)==p2_growth[month],"Seller movement fits Phase 2.")
    for row in data["seller_productivity_mix"]:
        require(close(row["common_seller_change"]+row["composition_gap_change"],row["total_change"]),"Average and mix")
    textile=data["textile_seller_cohorts"]
    for year in (2017,2018):
        expected=next(r for r in load(base/"category_period.csv") if r["category"]=="cama_mesa_banho" and r["period"]==f"matched_{year}")
        require(sum(r["gmv"] for r in textile if r["year"]==year)==Decimal(expected["gmv"]),"Textile matched GMV")
    for row in data["head_stability"]:
        require(row["head_count"]==math.ceil(row["active_sellers"]*.10),"Top count rounding")
        if row["overlap"] is not None:
            require(row["overlap"]<=row["head_count"] and row["overlap"]<=row["prior_head_active"],"Head movement")
    checks["cohort_censoring_merchant_composition_and_head_movement"]="PASS"

    tiers=data["seller_layers"]
    require({(r["seller_id"],r["as_of"]) for r in tiers}=={(r["seller_id"],r["as_of"]) for r in snapshots},
            "Every as-of seller has one tier.")
    for r in tiers:
        has_sample=min(r["w90_handoff_n"],r["w90_review_n"])>=cfg["quality"]["minimum_orders_each_signal"]
        require((r["tier"]=="U")== (not has_sample),"Quality-unknown gate")
    labels=data["future_labels_development_validation"]
    allowed=cfg["development"]+cfg["validation"]
    require({str(r["as_of"]) for r in labels}==set(allowed),"No labels for reserved or candidate cutoffs.")
    for row in labels:
        require(row["label_end_exclusive"]-row["as_of"]==timedelta(days=cfg["label_days"])
                and row["matured_at_exclusive"]-row["label_end_exclusive"]==timedelta(days=cfg["maturity_days"]),
                "Target and maturity boundaries")
        require((row["high_future_handoff_risk"] is None)==(row["label_state"]!="evaluable"),"No trade vs unknown vs zero risk")
    for row in data["risk_candidates"]:
        require(row["tier"]=="B" and str(row["as_of"])==cfg["candidate_snapshot"] and row["risk_reasons"],"Traceable candidate")
    require({str(r["as_of"]) for r in data["validation_only_risk_comparison"]}==set(cfg["validation"]),"Only internal validation")
    checks["tier_coverage_sample_gate_future_labels_and_reserved_holdout"]="PASS"
    return checks


def validate_risk_revision(history, labels, tables, candidates, cfg):
    """Independently check roster membership, future label states and unchanged main layers."""
    from src.phase3_risk import OperationalRank, evaluate_operational, operational_rank, quality_signals

    cutoff, = cfg["validation"]
    minimum = cfg["quality"]["minimum_orders_each_signal"]
    validation = {r["seller_id"]: r for r in history if str(r["as_of"]) == cutoff}
    keys = {(str(r["as_of"]), r["seller_id"]) for r in history}
    require(len(keys) == len(history), "Historical sellers are unique per cutoff.")
    require({day for day, _ in keys} == set(cfg["development"] + cfg["validation"] + [cfg["candidate_snapshot"]]),
            "Seller inputs contain only permitted cutoffs.")
    require(all(r["quality_minimum"] == minimum for r in history), "Every signal uses the frozen main minimum.")
    label_keys = {(str(r["as_of"]), r["seller_id"]) for r in labels}
    require(len(label_keys) == len(labels) and label_keys == {
        (day, seller) for day, seller in keys if day in cfg["development"] + cfg["validation"]
    }, "Labels cover exactly the historical sellers at permitted label cutoffs.")
    target = {r["seller_id"]: r for r in labels if str(r["as_of"]) == cutoff}
    require(len(validation) == 1908, "Internal known sellers")

    min_future = cfg["label"]["min_eligible_handoff_orders"]
    for row in labels:
        n, events = row["handoff_n"], row["handoff_events"]
        observed = row["future_observed_orders"]
        require(0 <= events <= n <= row["matured_single_completed"] <= observed, "Future order counts")
        state = ("no_observed_purchases" if observed == 0 else "no_eligible_handoff" if n == 0 else
                 "insufficient_handoff" if n < min_future else "evaluable")
        positive = None
        if state == "evaluable":
            positive = int(events >= cfg["label"]["min_late_events"] and events / n > row["handoff_benchmark"])
        require((row["label_state"], row["high_future_handoff_risk"]) == (state, positive),
                "No observed purchase, no eligible handoff, insufficient sample and assessed 0/1 remain distinct.")
        start, end, mature = (date.fromisoformat(str(row[k])) for k in
                              ("as_of", "label_end_exclusive", "matured_at_exclusive"))
        require(end - start == timedelta(days=cfg["label_days"]) and
                mature - end == timedelta(days=cfg["maturity_days"]), "Label horizon and maturation are frozen.")
    require({row["label_state"] for row in target.values()} ==
            {"no_observed_purchases", "no_eligible_handoff", "insufficient_handoff", "evaluable"}
            and any(row["high_future_handoff_risk"] == 0 for row in target.values()),
            "Actual labels exercise each observed state.")

    pool = {seller for seller, row in validation.items()
            if row["w90_handoff_n"] >= minimum and row["w90_review_n"] >= minimum}
    historical_fields = (set(OperationalRank._fields) -
                         {"rank", "rule", "selected", "ranking_score", "handoff_wilson_excess"})
    historical_only = [{key: row[key] for key in historical_fields} for row in validation.values()]
    frozen = operational_rank(historical_only)
    _, unavailable_roster = evaluate_operational(frozen, [])
    frozen_from_table = tuple(OperationalRank(*(row[k] for k in OperationalRank._fields))
                              for row in tables["operational_risk_roster"])
    require(frozen == frozen_from_table == operational_rank(historical_only[::-1]), "History-only ranking is stable.")
    require([row["seller_id"] for row in unavailable_roster if row["selected"]] ==
            [row["seller_id"] for row in tables["operational_risk_roster"] if row["selected"]]
            and all(row["label_state"] == "missing_label_record" and row["high_future_handoff_risk"] is None
                    for row in unavailable_roster), "Removing labels cannot change ranks or create negative labels.")

    expected = {
        "historical_raw_handoff": (19, 8, 427, 103),
        "handoff_wilson_peer_excess": (21, 9, 496, 109),
        "wilson_peer_excess": (22, 9, 498, 107),
    }
    scores = {
        "historical_raw_handoff": lambda r: r["w90_handoff_rate"],
        "handoff_wilson_peer_excess": lambda r: max(0, r["handoff_wilson_low"] - r["handoff_benchmark"]),
        "wilson_peer_excess": lambda r: r["risk_signal_score"],
    }
    k = math.ceil(len(pool) * .10)
    require((len(pool), k) == (323, 33), "History-only candidate count and K")
    comparison = {row["rule"]: row for row in tables["operational_risk_comparison"]}
    require(set(comparison) == set(expected), "All three ranking methods")
    for rule, score in scores.items():
        ordered = sorted(pool, key=lambda s: (-score(validation[s]), s))
        members = [row for row in tables["operational_risk_roster"] if row["rule"] == rule]
        require([row["seller_id"] for row in members] == ordered
                and [row["rank"] for row in members] == list(range(1, len(pool) + 1))
                and [row["seller_id"] for row in members if row["selected"]] == ordered[:k],
                "Each method uses the common history-only pool, rank ties by seller ID and the same K.")
        for row in members:
            label = target[row["seller_id"]]
            require(all(row[key] == label[key] for key in ("label_state", "high_future_handoff_risk",
                        "future_observed_orders", "label_end_exclusive", "matured_at_exclusive"))
                    and row["future_handoff_n"] == label["handoff_n"]
                    and row["future_handoff_events"] == label["handoff_events"], "Roster traces its joined label.")
        metric = comparison[rule]
        evaluable, hits, n, events = expected[rule]
        require((metric["candidate_pool_sellers"], metric["candidate_pool_label_evaluable"],
                 metric["candidate_pool_confirmed_high_risk"], metric["k"]) == (323, 222, 40, 33),
                "Common pool and future label coverage")
        require((metric["selected_label_evaluable"], metric["confirmed_hits"],
                 metric["selected_future_handoff_n"], metric["selected_future_handoff_events"]) == (evaluable, hits, n, events),
                f"Audited ranking results: {rule}")
        states = ("no_observed_purchases", "no_eligible_handoff", "insufficient_handoff", "missing_label_record")
        require(all(metric[state] == sum(target[s]["label_state"] == state for s in ordered[:k]) for state in states)
                and sum(metric[state] for state in states) == metric["selected_label_not_evaluable"] == k - evaluable,
                "Each unknown reason adds back to the selected unknown total.")
        for field, numerator, denominator in (
            ("selected_label_evaluable_rate", evaluable, k), ("precision_among_evaluable", hits, evaluable),
            ("confirmed_hits_over_selected", hits, k), ("coverage_of_pool_confirmed_high_risk", hits, 40),
        ):
            require(close(metric[field], numerator / denominator, 1e-8), f"Wrong metric denominator: {field}")

    signals = {(str(r["as_of"]), r["seller_id"]): r for r in tables["seller_independent_quality_signals"]}
    require(set(signals) == keys and len(signals) == len(tables["seller_independent_quality_signals"]),
            "Every historical seller has one supplemental quality row.")
    for row in history:
        signal = signals[str(row["as_of"]), row["seller_id"]]
        require(signal["tier"] == row["tier"], "Independent signals carry the existing main tier.")
        for kind, n_key, benchmark in (("handoff", "w90_handoff_n", "handoff_benchmark"),
                                       ("review", "w90_review_n", "low_review_benchmark")):
            enough = row[n_key] >= minimum
            flag = int(row[f"{kind}_wilson_low"] > row[benchmark]) if enough else None
            require(signal[f"{kind}_sample_sufficient"] == int(enough)
                    and signal[f"independent_{kind}_risk"] == flag, "Each risk uses only its own quality sample.")
    sample = {"quality_minimum": minimum, "w90_handoff_n": minimum, "w90_review_n": minimum - 1,
              "handoff_wilson_low": .2, "handoff_benchmark": .1, "review_wilson_low": .3, "low_review_benchmark": .1}
    handoff = quality_signals(sample)
    review = quality_signals({**sample, "w90_handoff_n": minimum - 1, "w90_review_n": minimum})
    equality = quality_signals({**sample, "handoff_wilson_low": .1})
    require((handoff["independent_handoff_risk"], handoff["independent_review_risk"]) == (1, None)
            and (review["independent_handoff_risk"], review["independent_review_risk"]) == (None, 1)
            and equality["independent_handoff_risk"] == 0, "Single-sample and equal-to-benchmark edge cases")

    latest = [r for r in history if str(r["as_of"]) == cfg["candidate_snapshot"]]
    require([sum(r["tier"] == tier for r in latest) for tier in "ABCDU"] == [198, 144, 29, 13, 1831],
            "Existing May main layer distribution")
    b = sorted((r for r in latest if r["tier"] == "B"),
               key=lambda r: (-r["risk_signal_score"], -r["w90_gmv"], r["seller_id"]))
    require([(i, r["seller_id"]) for i, r in enumerate(b, 1)] ==
            [(int(r["candidate_rank"]), r["seller_id"]) for r in candidates], "Original B list and order")
    u, = tables["u_layer_quality_audit"]
    expected_u = {"u_sellers": 1831, "both_samples_insufficient": 1815, "handoff_only_sufficient": 16,
                  "review_only_sufficient": 0, "high_value_sellers": 77, "high_value_gmv": Decimal("203548.88"),
                  "all_sellers_gmv": Decimal("2365719.89"), "independent_handoff_risk_sellers": 4,
                  "independent_review_risk_sellers": 0, "any_independent_risk_sellers": 4,
                  "no_confirmed_orders_90d_sellers": 831}
    require(all(u[k] == v for k, v in expected_u.items())
            and close(u["high_value_share_of_all_gmv"], 203548.88 / 2365719.89, 1e-8), "May U layer audit")

    return dict.fromkeys((
        "history_only_frozen_ranking_common_pool_and_k", "future_label_states_and_selected_metrics",
        "independent_quality_signals_and_u_layer_audit", "main_layers_and_b_roster",
        "allowed_feature_label_and_maturity_windows",
    ), "PASS")

