"""Render the ten Phase 2 figures from reconciled result tables."""

import matplotlib
matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import FuncFormatter


WINDOW = "Purchase months: Feb 2017 – Jul 2018 (18 comparable candidates)"
BLUE, TEAL, GOLD, RED, GRAY = "#295BA7", "#178078", "#D58E32", "#B44658", "#5E6D80"


def series(rows, field):
    return [float(row[field]) if row[field] is not None else np.nan for row in rows]


def labels(rows, field="purchase_month"):
    return [str(row[field])[:7] for row in rows]


def month_axis(ax, ticks):
    positions = list(range(0, len(ticks), 2))
    ax.set_xticks(positions, [ticks[i] for i in positions], rotation=25, ha="right")


def category_name(row):
    return (row["category_en"] or row["category"]).replace("_", " ")


def figure(axes=(1, 1), size=(9.2, 5.4)):
    return plt.subplots(*axes, figsize=size, squeeze=False)


def finish(fig, axes, title, path, note=WINDOW):
    for ax in axes.flat:
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=0.18, linewidth=0.7)
        ax.set_axisbelow(True)
    fig.suptitle(title, fontsize=15, fontweight="bold", x=0.07, ha="left")
    fig.text(0.07, 0.028, note, fontsize=8, color=GRAY)
    fig.tight_layout(rect=(0.02, 0.07, 0.99, 0.92))
    fig.savefig(path, dpi=155, facecolor="white")
    plt.close(fig)


def two_trends(rows, fields, title, output):
    fig, axes = figure((2, 1), (9.3, 6.0))
    for ax, (field, axis_label, color) in zip(axes.flat, fields):
        ax.plot(series(rows, field), color=color, marker="o", markersize=3.5, linewidth=2)
        ax.set_ylabel(axis_label)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:,.0f}"))
        month_axis(ax, labels(rows))
    finish(fig, axes, title, output)


def render(tables, output):
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.labelcolor": "#273547",
                        "text.color": "#18283A", "axes.facecolor": "#FFFFFF", "grid.color": "#8291A4"})
    trends = tables["platform_trends"]
    two_trends(trends, [("gmv", "Merchandise GMV (BRL)", BLUE), ("valid_order_count", "Delivered orders", TEAL)],
               "Platform merchandise GMV and orders", output / "01_platform_trends.png")
    two_trends(trends, [("active_seller_count", "Active sellers", BLUE), ("avg_seller_gmv", "GMV per seller (BRL)", TEAL)],
               "Seller supply and average output", output / "02_seller_trends.png")

    growth = [row for row in tables["growth_decomposition"] if row["pair_type"] == "monthly"]
    fig, axes = figure((2, 1), (10, 6))
    x = np.arange(len(growth))
    for ax, fields in zip(axes.flat, (("order_scale", "order_aov", "Order volume", "AOV"),
                                    ("seller_scale", "seller_yield", "Active sellers", "GMV per seller"))):
        first, second, a, b = fields
        ax.bar(x-0.17, np.array(series(growth, first)) / 1000, width=0.34, label=a, color=BLUE)
        ax.bar(x+0.17, np.array(series(growth, second)) / 1000, width=0.34, label=b, color=GOLD)
        ax.plot(x, np.array(series(growth, "delta_gmv")) / 1000, color=GRAY, marker=".", alpha=0.75, label="Net change")
        ax.axhline(0, color=GRAY, linewidth=0.7)
        ax.set_ylabel("Change (BRL thousand)")
        ax.legend(loc="upper left", ncol=3, frameon=False)
        month_axis(ax, labels(growth))
    finish(fig, axes, "Two views of month-over-month GMV change", output / "03_growth_decomposition.png")

    category = [r for r in tables["category_period"] if r["period"] == "all_candidate"][:10]
    fig, axes = figure((1, 1), (9, 5.5))
    ax = axes[0, 0]
    ax.barh([category_name(r) for r in category][::-1], np.array(series(category, "gmv"))[::-1] / 1e6, color=BLUE)
    ax.set_xlabel("Merchandise GMV (BRL million)")
    finish(fig, axes, "Top 10 categories by merchandise GMV", output / "04_category_ranking.png")

    matrix = [row for row in tables["category_growth"] if row["category_status"] == "translated" and
              min(row["prior_orders"], row["orders"]) >= 100]
    thresholds = tables["matrix_thresholds"][0]
    fig, axes = figure((1, 1), (10, 6))
    ax = axes[0, 0]
    for row in matrix:
        color = TEAL if row["gmv"] >= thresholds["size_threshold"] and row["growth_rate"] >= thresholds["growth_threshold"] else BLUE
        ax.scatter(float(row["gmv"]), float(row["growth_rate"]) * 100, color=color, alpha=0.72)
    focus = {row["category"]: row for row in sorted(matrix, key=lambda r: -r["gmv"])[:3] + matrix[:3]}
    for row in focus.values():
        ax.annotate(category_name(row), (float(row["gmv"]), float(row["growth_rate"]) * 100),
                    xytext=(5, -7 if row["category"] == "cama_mesa_banho" else 4), textcoords="offset points", fontsize=8)
    ax.set_xscale("log")
    ax.set_xlim(right=max(float(row["gmv"]) for row in matrix) * 1.5)
    ax.axvline(float(thresholds["size_threshold"]), color=GRAY, linestyle="--", linewidth=0.9)
    ax.axhline(float(thresholds["growth_threshold"]) * 100, color=GRAY, linestyle="--", linewidth=0.9)
    ax.set_xlabel("Feb–Jul 2018 merchandise GMV (BRL, log scale)")
    ax.set_ylabel("GMV growth vs Feb–Jul 2017 (%)")
    finish(fig, axes, "Category scale and growth in matched six-month windows", output / "05_category_matrix.png",
           "Translated categories with at least 100 orders in each window. Dashed lines are sample medians.")

    seller_state = [r for r in tables["state_trade"] if r["side"] == "seller"][:8]
    customer_state = {r["state"]: r["gmv"] for r in tables["state_trade"] if r["side"] == "customer"}
    fig, axes = figure()
    ax = axes[0, 0]
    x = np.arange(len(seller_state))
    ax.bar(x-0.18, np.array(series(seller_state, "gmv")) / 1e6, width=0.36, label="Seller state", color=BLUE)
    ax.bar(x+0.18, [float(customer_state.get(r["state"], 0))/1e6 for r in seller_state], width=0.36,
           label="Customer state", color=TEAL)
    ax.set_xticks(x, [r["state"] for r in seller_state])
    ax.set_ylabel("Merchandise GMV (BRL million)")
    ax.legend(frameon=False)
    finish(fig, axes, "Trade by seller and customer state", output / "06_regions.png", WINDOW + " | Top 8 by seller-state GMV")

    trade = {r["route"]: r for r in tables["trade_routes"]}
    route = {r["segment"]: r for r in tables["grouped_quality"] if r["quality_group"] == "route"}
    route_keys = ("within_state", "cross_state")
    fig, axes = figure((2, 2), (8.6, 6.1))
    definitions = [
        (trade, "avg_item_freight", "Mean item freight (BRL)", 1),
        (route, "delivery_p50_days", "Delivery P50 (days)", 1),
        (route, "delivery_late_rate", "Late delivery (%)", 100),
        (route, "low_review_rate", "Low review (%)", 100),
    ]
    for ax, (values, field, axis_label, factor) in zip(axes.flat, definitions):
        y = [float(values[key][field]) * factor for key in route_keys]
        bars = ax.bar(["Within state", "Cross state"], y, color=[BLUE, TEAL], width=0.52)
        ax.bar_label(bars, labels=[f"{value:.2f}" for value in y], padding=3)
        ax.set_ylim(0, max(y) * 1.2)
        ax.set_ylabel(axis_label)
    finish(fig, axes, "Within-state and cross-state orders", output / "07_route_quality.png",
           WINDOW + " | Freight uses eligible items. Quality uses delivered single-seller orders.")

    sellers = tables["seller_distribution"]
    fig, axes = figure((1, 2), (10, 5))
    for ax, field, caption in zip(axes.flat, ("gmv", "order_count"), ("Period seller GMV (BRL)", "Period seller orders")):
        values = [float(r[field]) for r in sellers if r[field] > 0]
        bins = np.geomspace(min(values), max(values), 22)
        ax.hist(values, bins=bins, color=BLUE, edgecolor="white")
        ax.set_xscale("log")
        ax.set_xlabel(caption + " (log scale)")
        ax.set_ylabel("Number of sellers")
    finish(fig, axes, "Seller trading scale is unevenly distributed", output / "08_seller_distribution.png")

    fig, axes = figure()
    ax = axes[0, 0]
    ax.plot([0, *series(sellers, "cumulative_seller_share")], [0, *series(sellers, "cumulative_gmv_share")],
            color=BLUE, linewidth=2)
    ax.plot([0, 1], [0, 1], color=GRAY, linestyle="--", linewidth=0.8, label="Equal-share reference")
    for row in tables["period_concentration"]:
        share = float(row["gmv_share"])
        x = row["seller_count"] / row["active_seller_count"]
        ax.scatter(x, share, color=TEAL, zorder=3)
        ax.annotate(f"Top {row['top_percent']}%: {share:.1%}", (x, share), xytext=(7, -2),
                    textcoords="offset points", fontsize=8)
    ax.set_xlabel("Cumulative share of sellers, largest first")
    ax.set_ylabel("Cumulative merchandise GMV share")
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:.0%}"))
    ax.legend(loc="lower right", frameon=False)
    finish(fig, axes, "Cumulative seller contribution", output / "09_seller_contribution.png")

    quality = tables["monthly_quality"]
    fig, axes = figure((3, 1), (10, 8))
    ax1, ax2, ax3 = axes.flat
    ax1.bar(np.arange(len(trends)), np.array(series(trends, "gmv")) / 1000, color=BLUE, alpha=0.85)
    ax1.set_ylabel("GMV (BRL thousand)")
    ax2.plot(series(quality, "delivery_p50_days"), color=TEAL, label="P50")
    ax2.plot(series(quality, "average_delivery_days"), color=GRAY, linestyle="--", label="Mean")
    ax2.set_ylabel("Delivery (days)")
    ax2.legend(frameon=False, ncol=2)
    for field, name, color in [("delivery_late_rate", "Late delivery", BLUE),
                               ("handoff_late_rate", "Late handoff", GOLD),
                               ("low_review_rate", "Low review", RED)]:
        ax3.plot(np.array(series(quality, field))*100, color=color, marker=".", label=name)
    ax3.set_ylabel("Eligible orders (%)")
    ax3.legend(loc="upper left", ncol=3, frameon=False)
    for ax in axes.flat:
        month_axis(ax, labels(quality))
    finish(fig, axes, "Transaction growth and service quality", output / "10_platform_quality.png",
           WINDOW + " | Handoff uses single-seller orders. All rates use their own eligible denominators.")
