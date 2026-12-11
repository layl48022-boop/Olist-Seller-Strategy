"""Validate pre-label selection, post-label accounting and Phase 3 invariants."""

from collections import Counter, defaultdict
from decimal import Decimal
from math import ceil, isclose

from src.phase3_features import cents
from src.phase4_evaluation import LABEL_STATES, candidate_pools, random_order


def require(condition, explanation):
    if not condition:
        raise AssertionError(explanation)


def verify_freeze(history, frozen, decisions, cfg):
    candidate_counts = {}
    methods = defaultdict(dict)
    members = defaultdict(dict)
    random_draws = defaultdict(list)
    chosen = defaultdict(list)
    for row in frozen["candidate_pools"]:
        key = (row["as_of"], row["pool"])
        require(row["seller_id"] not in members[key], "Duplicate candidate.")
        members[key][row["seller_id"]] = row
        require("label_state" not in row and "high_future_handoff_risk" not in row, "Future field in candidate export.")
    for row in frozen["frozen_operational_lists"]:
        chosen[row["as_of"], row["pool"], row["method"], row["budget"]].append(row["seller_id"])
    for row in frozen["frozen_ranks"]:
        methods[row["as_of"], row["pool"]].setdefault(row["method"], []).append(row)
    for row in frozen["frozen_random_ranks"]:
        random_draws[row["as_of"], row["pool"], row["replicate"]].append(row)
    for day, rows in history.items():
        minimum = cfg["quality"]["minimum_orders_each_signal"]
        by_id = {r["seller_id"]: r for r in rows}
        require(len(by_id) == len(rows) and all(str(r["as_of"]) == day for r in rows), "History key grain.")
        expected = {
            "dual": {s for s, r in by_id.items() if r["w90_handoff_n"] >= minimum and r["w90_review_n"] >= minimum},
            "handoff": {s for s, r in by_id.items() if r["w90_handoff_n"] >= minimum},
            "high_value_risk": {s for s, r in by_id.items() if r["tier"] == "B"},
        }
        for pool, ids in expected.items():
            key = (day, pool)
            candidate_counts[key] = len(ids)
            require(set(members[key]) == ids, f"Candidate pool inputs: {key}")
            budgets = [r for r in frozen["frozen_budget_spec"] if (r["as_of"], r["pool"]) == key]
            require(len(budgets) == len(decisions["budgets"]["fixed"]) + len(decisions["budgets"]["percent"]),
                    "All budgets exist.")
            for row in budgets:
                expected_k = row["requested"] if row["budget_kind"] == "fixed" else ceil(len(ids) * row["requested"] / 100)
                require(row["k"] == min(len(ids), expected_k) and row["pool_size"] == len(ids), "Same clipped budget.")

            enabled = set(decisions["methods"]) - {"random", *decisions["unavailable_methods"].get(pool, [])}
            require(set(methods[key]) == enabled, "All eligible methods are frozen.")
            for method, rows_ranked in methods[key].items():
                require([r["rank"] for r in rows_ranked] == list(range(1, len(ids) + 1)), "Ranks unique and complete.")
                require([r["seller_id"] for r in rows_ranked] ==
                        sorted(ids, key=lambda s: (-members[key][s][method], s)), "Stable score sorting.")
                for budget in budgets:
                    select = chosen[*key, method, budget["budget"]]
                    require(select == [r["seller_id"] for r in rows_ranked[:budget["k"]]], "Nested cutoff list prefix.")
            for draw in range(decisions["random"]["repeats"]):
                rank_rows = random_draws[*key, draw]
                rids = [r["seller_id"] for r in rank_rows]
                require(len(rids) == len(ids) and set(rids) == ids and
                        [r["rank"] for r in rank_rows] == list(range(1, len(ids) + 1))
                        and rids == random_order(sorted(ids), decisions["random"]["seed"], day, pool, draw),
                        "Random ranks must be reproducible full pool permutations.")

    internal = decisions["windows"]["internal"]
    require(len(history[internal]) == 1908 and candidate_counts[internal, "dual"] == 323, "Phase 3 internal cohort.")
    return dict.fromkeys(("historical_candidate_rules_and_grain", "common_budgets_and_stable_nested_ranks",
                          "all_seeded_permutations_verified"), "PASS")


def validate_maturity(labels, groups, platform, cfg):
    for row in labels:
        state, positive = row["label_state"], row["high_future_handoff_risk"]
        n, events, observed = row["handoff_n"], row["handoff_events"], row["future_observed_orders"]
        minimum = cfg["label"]["min_eligible_handoff_orders"]
        require(0 <= events <= n <= row["matured_single_completed"] <= observed, "Outcome measures telescope.")
        correct_state = (LABEL_STATES[0] if not observed else LABEL_STATES[1] if not n else LABEL_STATES[2]
                         if n < minimum else LABEL_STATES[3])
        expected = int(events >= cfg["label"]["min_late_events"] and events / n > row["handoff_benchmark"]) \
            if correct_state == "evaluable" else None
        require(state == correct_state and positive == expected, "Unknown, non-risk and confirmed risk kept distinct.")
    for day, observations in groups.items():
        require(len({r["seller_id"] for r in observations}) == len(observations), "One label observation per seller.")
        for name in ("handoff_n", "handoff_events"):
            require(sum(int(r[name]) for r in observations) == platform[day][name], "Independent platform order count.")
    return "PASS"


def validate_evaluation(frozen, data, platform, policy):
    joined = {(r["as_of"], r["pool"], r["seller_id"]): r for r in data["candidate_label_evidence"]}
    methods = defaultdict(list)
    draws = defaultdict(list)
    pool_audits = {(r["as_of"], r["pool"]): r for r in data["candidate_pool_outcomes"]}
    budget_sizes = {(r["as_of"], r["pool"], r["budget"]): r["k"] for r in frozen["frozen_budget_spec"]}
    for row in frozen["frozen_ranks"]:
        methods[row["as_of"], row["pool"], row["method"]].append(row["seller_id"])
    for row in frozen["frozen_random_ranks"]:
        draws[row["as_of"], row["pool"], row["replicate"]].append(row["seller_id"])

    def compare(row, seller_ids):
        day, pool, k = row["as_of"], row["pool"], row["selected_sellers"]
        observed = [joined[day, pool, s] for s in seller_ids[:k]]
        states = Counter(r["label_state"] for r in observed)
        expected = {
            "historical_gmv_cents": sum(r["historical_gmv_cents"] for r in observed),
            "historical_late_orders": sum(r["historical_late_orders"] for r in observed),
            "future_eligible_handoffs": sum(r["handoff_n"] for r in observed),
            "future_late_orders": sum(r["handoff_events"] for r in observed),
            "confirmed_hits": sum(r["high_future_handoff_risk"] == 1 for r in observed),
            "evaluable": states["evaluable"], **{state: states[state] for state in LABEL_STATES[:3]},
        }
        require(len(observed) == k and all(row[key] == val for key, val in expected.items()), "Independent list totals.")
        pool_total = pool_audits[day, pool]
        require(k - states["evaluable"] == sum(states[s] for s in LABEL_STATES[:3]) == row["selected_unevaluable"],
                "Each unknown has a reason.")
        for field, numerator, denominator in (
            ("historical_gmv_coverage", expected["historical_gmv_cents"], pool_total["pool_historical_gmv_cents"]),
            ("historical_risk_order_coverage", expected["historical_late_orders"], pool_total["pool_historical_late_orders"]),
            ("confirmed_high_risk_seller_coverage", expected["confirmed_hits"], pool_total["pool_confirmed_hits"]),
            ("future_eligible_handoff_coverage_pool", expected["future_eligible_handoffs"], pool_total["pool_future_eligible_handoffs"]),
            ("future_late_order_coverage_pool", expected["future_late_orders"], pool_total["pool_future_late_orders"]),
            ("future_late_order_coverage_platform", expected["future_late_orders"], platform[day]["handoff_events"]),
            ("selected_evaluable_rate", expected["evaluable"], k),
            ("precision_among_evaluable", expected["confirmed_hits"], expected["evaluable"]),
            ("confirmed_hits_over_selected", expected["confirmed_hits"], k),
            ("future_late_orders_per_slot", expected["future_late_orders"], k),
        ):
            require((not denominator and row[field] is None) or
                    (denominator and isclose(row[field], numerator / denominator, rel_tol=0, abs_tol=1e-8)),
                    f"Correct denominator: {field}")

    by_method = defaultdict(list)
    for row in data["strategy_evaluation"]:
        key = (row["as_of"], row["pool"])
        require(row["selected_sellers"] == budget_sizes[*key, row["budget"]], "Comparable selected size.")
        by_method[*key, row["method"]].append(row)
        if row["method"] != "random":
            compare(row, methods[*key, row["method"]])
    audit_repeats = defaultdict(list)
    for row in data["random_replicate_metrics"]:
        compare(row, draws[row["as_of"], row["pool"], row["replicate"]])
        audit_repeats[row["as_of"], row["pool"], row["budget"]].append(row)
    for rows in by_method.values():
        ordered = sorted(rows, key=lambda r: r["selected_sellers"])
        require(all(a["future_late_orders"] <= b["future_late_orders"] and a["confirmed_hits"] <= b["confirmed_hits"]
                    and a["historical_gmv_cents"] <= b["historical_gmv_cents"] for a, b in zip(ordered, ordered[1:])),
                "Increasing slots cannot remove merchants, GMV or observed risk events.")
    states = Counter(r["label_state"] for r in joined.values() if r["as_of"] == policy["windows"]["holdout"])
    require(states["insufficient_handoff"] > 0 and any(
        r["handoff_events"] > 0 and r["label_state"] == "insufficient_handoff" for r in joined.values()),
        "Unknown seller labels retain observed late orders.")
    for row in data["strategy_evaluation"]:
        if row["method"] == "random":
            values = audit_repeats[row["as_of"], row["pool"], row["budget"]]
            require(len(values) == policy["random"]["repeats"] and isclose(
                row["future_late_orders"], sum(r["future_late_orders"] for r in values) / len(values), abs_tol=1e-8),
                "Repeated random baseline means match draws.")
    return dict.fromkeys(("all_budget_results_rebuilt_from_sellers", "coverage_monotonic_and_budget_fairness",
                          "unknown_labels_separate_from_order_events", "seeded_replicate_aggregates"), "PASS")


def validate_strategy_and_models(strategy, simulation, experiment, cfg):
    assignments = strategy["may_strategy_assignments"]
    b = Counter(r["strategy"] for r in assignments if r["tier"] == "B")
    require(b == {"B_handoff": 34, "B_review": 77, "B_dual": 33}, "May B subgroup counts.")
    require(Counter(r["tier"] for r in assignments) == {"A": 198, "B": 144, "C": 29, "D": 13, "U": 1831}, "May layers.")
    u = [r for r in assignments if r["tier"] == "U"]
    require(sum(r["value_is_high"] for r in u) == 77 and
            sum(cents(r["w90_gmv"]) for r in u if r["value_is_high"]) == 20354888 and
            sum(r["independent_handoff_risk"] == 1 for r in u) == 4 and
            sum(r["w90_orders"] == 0 for r in u) == 831, "May U independent signals and value.")
    cases = strategy["may_anonymous_cases"]
    require(len(cases) >= 5 and len({r["seller_alias"] for r in cases}) == len(cases) and
            {r["as_of"] for r in cases} == {cfg["windows"]["case_snapshot"]}, "Anonymized May cases only.")
    for row in strategy["may_diagnosis_roster"]:
        for suffix, expected in (("n", "w90_review_n"), ("low", "w90_low_review_events")):
            cells = [val for key, val in row.items()
                     if key.startswith(("before_delivery_", "at_or_after_delivery_")) and key.endswith("_"+suffix)]
            require(len(cells) == 6 and sum(cells) == row[expected], "May review segments match accepted snapshot.")
    for row in simulation["simulation_sensitivity"]:
        expected = (row["observed_future_late_orders"] * Decimal(str(row["assumed_participation"]))
                    * Decimal(str(row["assumed_relative_late_reduction"])))
        require(abs(row["hypothetical_late_orders_avoided"] - expected) <= Decimal(".00005")
                and row["evidence_type"] == "hypothetical_scenario", "Scenario arithmetic and evidence type.")
    sample = experiment["experiment_sample_size_sensitivity"]
    for row in sample:
        require(row["cluster_design_effect"] >= 1 and row["randomized_sellers_total"] == row["randomized_sellers_per_arm"] * 2
                and row["randomized_sellers_per_arm"] >= row["exposed_sellers_per_arm"], "Cluster and attrition adjustments.")
    return dict.fromkeys(("accepted_may_layers_and_diagnostic_cases", "may_review_timing_reconciled",
                          "simulation_arithmetic_and_labeling", "clustered_experiment_power_scenarios"), "PASS")
