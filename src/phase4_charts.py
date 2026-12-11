"""Render the phase's decision, coverage, simulation and experiment figures."""

import matplotlib
matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import numpy as np

PALETTE = ["#375a9e", "#256e70", "#b65856", "#b88138", "#603c92", "#2a7e55", "#657483"]
METHODS = {
    "raw_handoff": "Raw handoff", "handoff_wilson": "Handoff Wilson gap", "combined_wilson": "Combined Wilson",
    "historical_gmv": "Historical GMV", "historical_late_orders": "Historical late orders",
    "excess_risk_volume": "Historical excess proxy", "random": "Random mean",
}


def canvas(title, note, count=1, size=(10.2, 5.5)):
    fig, axes = plt.subplots(1, count, squeeze=False, figsize=size)
    fig.suptitle(title, x=.065, ha="left", fontweight="bold", fontsize=15)
    fig.text(.065, .022, note, fontsize=8, color="#44566a")
    return fig, axes[0]


def save(fig, axes, root, file):
    for ax in axes:
        ax.spines[["top", "right"]].set_visible(False)
        ax.set_axisbelow(True)
        ax.grid(axis="y", alpha=.16)
    fig.tight_layout(rect=(.035, .066, .98, .92))
    fig.savefig(root / f"{file}.png", dpi=145, facecolor="white")
    plt.close(fig)


def render(tables, root, policy):
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "text.color": "#162637"})
    display = policy["display"]
    day, pool, focus = (display[k] for k in ("curve_cutoff", "focus_pool", "focus_budget"))
    budgets = display["comparison_budgets"]
    subset = [r for r in tables["strategy_evaluation"] if r["as_of"] == day and r["pool"] == pool]
    lookup = {(r["method"], r["budget"]): r for r in subset}
    shown = [lookup[method, focus] for method in METHODS]
    dates = "Decision 1 Jun 2018; purchases 1–30 Jun; completion strictly before 31 Jul (where applicable)."

    tiers = list("ABCDU")
    assignments = tables["may_strategy_assignments"]
    fig, axes = canvas("Seller tiers and operating tracks",
        "Decision 1 May 2018; confirmed prior-90-day trade. Main tier uses the locked Phase 3 rules.", count=2)
    amount = [sum(x["w90_gmv"] for x in assignments if x["tier"] == t) for t in tiers]
    counts = [sum(x["tier"] == t for x in assignments) for t in tiers]
    tick = ["A maintain", "B intervene", "C grow", "D standard", "U observe"]
    axes[0].barh(tick, counts, color=PALETTE[0:5])
    axes[0].invert_yaxis()
    axes[0].set_xlabel("Known sellers")
    axes[1].barh(tick, [float(x) / 1e3 for x in amount], color=PALETTE[0:5])
    axes[1].invert_yaxis()
    axes[1].set_xlabel("Historical GMV (thousand BRL)")
    save(fig, axes, root, "01_operating_tracks")

    fig, axes = canvas("Risk triggers call for different diagnostics",
        "1 May 2018. Main B: 144 sellers. U with only an adequate handoff sample: 16 sellers. Signals use Wilson lower bounds.",
        count=2)
    axes[0].bar(["Handoff only", "Review only", "Both"], [sum(x["strategy"] == k for x in assignments)
                for k in ("B_handoff", "B_review", "B_dual")], color=PALETTE[:3])
    axes[0].set_ylabel("B-layer sellers")
    axes[1].bar(["Triggered", "Adequate, no trigger"], [
        sum(x["tier"] == "U" and x["independent_handoff_risk"] == status for x in assignments) for status in (1, 0)
    ], color=PALETTE[1:3])
    axes[1].set_ylabel("U-layer sellers with adequate handoff")
    save(fig, axes, root, "02_quality_signals")

    for metric, title, unit, file in (
        ("future_late_order_coverage_pool", "Holding more slots covers more future late handoffs", "Share of pool's future late handoffs", "03_future_risk_coverage"),
        ("historical_gmv_coverage", "Trade scale and future risk reward different rankings", "Share of pool's prior 90-day GMV", "04_historical_gmv_coverage"),
    ):
        fig, axes = canvas(title, dates + " Same dual-sample candidate pool and slots.")
        ax = axes[0]
        for (method, name), color in zip(METHODS.items(), PALETTE, strict=True):
            rows = [lookup[method, budget] for budget in budgets]
            xs = [r["selected_sellers"] for r in rows]
            ax.plot(xs, [r[metric] for r in rows], label=name, marker="o", color=color,
                    linestyle="--" if method == "random" else "-")
        ci = {r["budget"]: r for r in tables["random_uncertainty"]
              if r["as_of"] == day and r["pool"] == pool and r["metric"] == metric}
        ax.fill_between(xs, [ci[b]["p05"] for b in budgets], [ci[b]["p95"] for b in budgets],
                        color=PALETTE[-1], alpha=.12, label="Random 5th–95th percentiles")
        ax.set(xlabel="Seller slots", ylabel=unit)
        ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.legend(frameon=False, ncols=2, fontsize=8)
        save(fig, axes, root, file)

    fig, axes = canvas("Confirmed high-risk seller coverage at 30 slots",
        dates + " Shared dual-sample pool; all confirmed high-risk sellers form the denominator.")
    ax = axes[0]
    ax.barh(list(METHODS.values()), [r["confirmed_high_risk_seller_coverage"] for r in shown], color=PALETTE)
    ax.invert_yaxis()
    ax.xaxis.set_major_formatter(PercentFormatter(1))
    ax.set_xlabel("Share of confirmed high-risk pool sellers")
    save(fig, axes, root, "05_holdout_confirmed_seller_coverage")

    fig, axes = canvas("Label availability differs across the frozen lists",
        dates + " Top 30 in the dual-sample pool. Missing risk label stays unknown.")
    ax = axes[0]
    bottom = np.zeros(len(METHODS))
    for index, (field, label) in enumerate((
        ("evaluable", "Evaluable"), ("insufficient_handoff", "Only 1–4 eligible handoffs"),
        ("no_eligible_handoff", "Purchases, zero eligible handoffs"), ("no_observed_purchases", "No observed purchases"),
    )):
        values = [r[field] for r in shown]
        ax.barh(list(METHODS.values()), values, left=bottom, label=label, color=PALETTE[index])
        bottom += values
    ax.invert_yaxis()
    ax.legend(frameon=False, ncols=2, fontsize=8)
    ax.set_xlabel("Sellers per list")
    save(fig, axes, root, "06_holdout_label_visibility")

    fig, axes = canvas("Marginal coverage can change as capacity grows",
        dates + " Each point covers the additional fixed-budget tranche in the dual-sample pool.")
    ax = axes[0]
    for (method, label), color in zip(METHODS.items(), PALETTE, strict=True):
        rows = [r for r in tables["budget_marginal_coverage"]
                if (r["as_of"], r["pool"], r["method"]) == (day, pool, method)]
        ax.plot([r["slots"] for r in rows], [r["events_per_additional_slot"] for r in rows],
                color=color, marker="o", label=label)
    ax.set(xlabel="Total slots after adding tranche", ylabel="Future late orders per additional slot")
    ax.legend(frameon=False, ncols=2, fontsize=8)
    save(fig, axes, root, "07_marginal_risk_coverage")

    fig, axes = canvas("Hypothetical reductions depend on participation and effectiveness",
        "Simulation only. Jun holdout dual pool, 30 slots, historical late-order ranking. Values use observed late orders offline.")
    params = policy["simulation"]
    sims = {(r["assumed_participation"], r["assumed_relative_late_reduction"]): r
            for r in tables["simulation_sensitivity"] if (r["pool"], r["budget"], r["method"], r["action_assumption"])
            == (pool, focus, "historical_late_orders", "handoff_coaching")}
    participants, reductions = params["participation"], params["late_reduction"]
    grid = np.array([[float(sims[p, e]["hypothetical_late_orders_avoided"]) for e in reductions] for p in participants])
    ax = axes[0]
    picture = ax.imshow(grid, cmap="Blues", aspect="auto")
    ax.set_xticks(range(len(reductions)), [f"{v:.0%}" for v in reductions])
    ax.set_yticks(range(len(participants)), [f"{v:.0%}" for v in participants])
    ax.set(xlabel="Assumed relative reduction", ylabel="Assumed participation")
    fig.colorbar(picture, ax=ax, label="Hypothetical late orders avoided")
    for (i, j), value in np.ndenumerate(grid):
        ax.text(j, i, f"{value:.1f}", ha="center", va="center", color="white" if value > grid.max() * .55 else "#162637")
    save(fig, axes, root, "08_hypothetical_effect")

    fig, axes = canvas("Clustered A/B planning needs more sellers at smaller MDEs",
        "Planning only. Two-sided alpha 5%, power 80%; development baseline; adjusted for merchant size variation and exposure.",
        count=2, size=(11, 5.4))
    exp = policy["experiment"]
    data = {(r["active_exposure_days"], r["mde_absolute"], r["assumed_icc"]): r["randomized_sellers_total"]
            for r in tables["experiment_sample_size_sensitivity"]}
    for ax, span in zip(axes, exp["windows_days"], strict=True):
        for i, rho in enumerate(exp["rho"]):
            ax.plot([p * 100 for p in exp["mde"]], [data[span, p, rho] for p in exp["mde"]],
                    label=f"ICC {rho:g}", color=PALETTE[i], marker="o")
        ax.set_title(f"{span}-day active exposure")
        ax.set(xlabel="Absolute MDE (percentage points)", ylabel="Total randomized sellers", yscale="log")
        ax.legend(frameon=False)
    save(fig, axes, root, "09_experiment_sample_size")
