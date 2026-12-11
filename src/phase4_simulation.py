"""Translate observed risk coverage into explicitly hypothetical benefit scenarios."""

from decimal import Decimal, ROUND_HALF_UP


def rounded(value):
    return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def simulate(evaluation, policy):
    settings = policy["simulation"]
    holdout = policy["windows"]["holdout"]
    scenarios, comparison = [], []
    for row in evaluation:
        if row["as_of"] != holdout:
            continue
        slots = int(row["selected_sellers"])
        risk = Decimal(str(row["future_late_orders"]))
        context = {field: row[field] for field in ("as_of", "pool", "method", "budget")}
        for action, cost in settings["units"].items():
            resource = slots * cost
            for attendance in settings["participation"]:
                for effect in settings["late_reduction"]:
                    decrease = risk * Decimal(str(attendance)) * Decimal(str(effect))
                    scenario = {
                        **context, "selected_sellers": slots, "observed_future_late_orders": risk,
                        "action_assumption": action, "assumed_units_per_seller": cost, "total_assumed_units": resource,
                        "assumed_participation": attendance, "assumed_relative_late_reduction": effect,
                        "hypothetical_late_orders_avoided": rounded(decrease),
                        "hypothetical_avoided_per_100_units": rounded(decrease * 100 / resource) if resource else None,
                        "evidence_type": "hypothetical_scenario",
                    }
                    scenarios.append(scenario)
                    if (attendance, effect) == (settings["reference_participation"], settings["reference_late_reduction"]):
                        comparison.append(scenario.copy())
    return {"simulation_sensitivity": scenarios, "simulation_resource_comparison": comparison}
