"""Read the accepted MySQL model, reconcile Phase 2 results and render charts."""

import argparse
import csv
import hashlib
import json
import math
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from tempfile import TemporaryDirectory

from src.db_connection import check_mysql, mysql_engine
from tests.phase2_validation import validate


ROOT = Path(__file__).resolve().parents[1]
WINDOW = (date(2017, 2, 1), date(2018, 7, 1))
CENT = Decimal("0.01")
RATE = Decimal("0.00000001")
TOP_FRACTIONS = (1, 5, 10, 20)


def rounded(value, unit=RATE):
    return value.quantize(unit, rounding=ROUND_HALF_UP)


def ratio(numerator, denominator):
    return rounded(Decimal(numerator) / Decimal(denominator)) if denominator else None


def quantile(values, p):
    ordered = sorted(Decimal(value) for value in values)
    position = Decimal(len(ordered) - 1) * Decimal(p)
    lo, hi = math.floor(position), math.ceil(position)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo)


def symmetric(before, after, previous_n, current_n):
    if not previous_n or not current_n:
        raise ValueError("对称分解要求两个规模分母均为正。")
    a0, a1 = before / previous_n, after / current_n
    scale = rounded((current_n - previous_n) * (a0 + a1) / 2, CENT)
    return scale, after - before - scale


def statements():
    for path in sorted((ROOT / "sql" / "phase2").glob("*.sql")):
        label = None
        lines = []
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            value = line.strip()
            if value.startswith("-- result:"):
                if label is not None or lines:
                    raise ValueError(f"SQL 段未终止：{path.name}")
                label = value.split(":", 1)[1].strip()
            elif value and not value.startswith("--"):
                lines.append(line)
                if value.endswith(";"):
                    if label is None:
                        raise ValueError(f"SQL 缺少结果名：{path.name}")
                    yield label, "\n".join(lines)
                    label, lines = None, []
        if label is not None or lines:
            raise ValueError(f"SQL 段未终止：{path.name}")


def query_project(project):
    engine = mysql_engine(project)
    try:
        with engine.connect() as connection:
            server = check_mysql(connection)
            if server["database"] != "olist_strategy":
                raise ValueError("阶段 2 使用正式项目库 olist_strategy。")
            connection.commit()
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            connection.exec_driver_sql("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
            tables = {}
            for name, sql in statements():
                if name in tables:
                    raise ValueError(f"重复结果名：{name}")
                rows = connection.exec_driver_sql(sql, execution_options={"no_parameters": True}).mappings()
                tables[name] = [dict(row) for row in rows]
            return server, tables
    finally:
        engine.dispose()


def growth(rows):
    results = []
    for row in rows:
        a, b = row["prior_gmv"], row["gmv"]
        order_scale, order_yield = symmetric(a, b, row["prior_order_count"], row["order_count"])
        seller_scale, seller_yield = symmetric(a, b, row["prior_seller_count"], row["seller_count"])
        prior_order, order = row["prior_order_count"], row["order_count"]
        prior_items, items = row["prior_item_count"], row["item_count"]
        prior_aov, aov = a / prior_order, b / order
        unit_contribution = rounded(
            (Decimal(items) / order - Decimal(prior_items) / prior_order) * (a / prior_items + b / items) / 2)
        result = {**row, "delta_gmv": b - a, "order_scale": order_scale, "order_aov": order_yield,
                  "seller_scale": seller_scale, "seller_yield": seller_yield,
                  "delta_aov": rounded(aov - prior_aov), "aov_items_per_order": unit_contribution,
                  "aov_item_price": rounded(aov - prior_aov) - unit_contribution}
        results.append(result)
    return results


def category_growth(rows, concentration):
    all_categories = {r["category"]: r for r in rows if r["period"] == "all_candidate"}
    matched = {(r["period"], r["category"]): r for r in rows if r["period"] != "all_candidate"}
    shares = {r["category"]: ratio(r["top10_gmv"], r["gmv"]) for r in concentration}
    result = []
    for category, identity in all_categories.items():
        a = matched.get(("matched_2017", category), {})
        b = matched.get(("matched_2018", category), {})
        prior, current = a.get("gmv") or Decimal(0), b.get("gmv") or Decimal(0)
        n0, n1 = a.get("active_seller_count", 0), b.get("active_seller_count", 0)
        scale, yield_change = symmetric(prior, current, n0, n1) if n0 and n1 else (None, None)
        result.append({"category": category, "category_en": identity["category_en"],
                       "category_status": identity["category_status"], "period_gmv": identity["gmv"],
                       "prior_gmv": prior, "gmv": current, "delta_gmv": current - prior,
                       "growth_rate": ratio(current - prior, prior),
                       "prior_orders": a.get("valid_order_count", 0), "orders": b.get("valid_order_count", 0),
                       "prior_sellers": n0, "sellers": n1,
                       "prior_avg_seller_gmv": ratio(prior, n0), "avg_seller_gmv": ratio(current, n1),
                       "seller_scale": scale, "seller_yield": yield_change,
                       "full_period_top10_share": shares[category]})
    net_growth = sum(r["delta_gmv"] for r in result)
    prior_total = sum(r["prior_gmv"] for r in result)
    for r in result:
        r["share_of_platform_growth"] = ratio(r["delta_gmv"], net_growth) if abs(net_growth) >= prior_total / 100 else None
    return sorted(result, key=lambda r: (-r["delta_gmv"], r["category"]))


def classify(rows, min_orders, threshold_percentile):
    eligible = [row for row in rows if row["category_status"] == "translated"
                and min(row["prior_orders"], row["orders"]) >= min_orders and row["growth_rate"] is not None]
    size = quantile([row["gmv"] for row in eligible], threshold_percentile)
    rate = quantile([row["growth_rate"] for row in eligible], threshold_percentile)
    category_labels = {
        r["category"]: ("高规模" if r["gmv"] >= size else "低规模") + "·"
        + ("高增长" if r["growth_rate"] >= rate else "低增长")
        for r in eligible
    }
    return category_labels, size, rate


def derive(tables):
    tables["growth_decomposition"] = growth(tables["growth_pair_inputs"])
    categories = category_growth(tables["category_period"], tables["category_concentration"])
    labels, _, _ = classify(categories, 100, "0.5")
    sensitivity = []
    changes = []
    for min_orders, percentile in ((100, "0.5"), (50, "0.5"), (200, "0.5"), (100, "0.6")):
        alternative, threshold_gmv, threshold_growth = classify(categories, min_orders, percentile)
        shared = labels.keys() & alternative.keys()
        switched = sorted(name for name in shared if labels[name] != alternative[name])
        sensitivity.append({"min_orders_each_period": min_orders, "percentile": percentile,
                            "eligible_categories": len(alternative), "size_threshold": threshold_gmv,
                            "growth_threshold": threshold_growth, "common_categories": len(shared),
                            "changed_classes": len(switched)})
        changes.extend({"min_orders_each_period": min_orders, "percentile": percentile, "category": name,
                        "baseline_class": labels.get(name), "alternative_class": alternative.get(name)}
                       for name in sorted(labels.keys() | alternative.keys())
                       if labels.get(name) != alternative.get(name))
    for row in categories:
        row["matrix_class"] = labels.get(row["category"], "样本不足或品类未确认")
    tables["category_growth"] = categories
    tables["matrix_thresholds"] = sensitivity
    tables["matrix_sensitivity_details"] = changes

    sellers = tables["seller_distribution"]
    total = tables["platform_period"][0]["gmv"]
    tables["period_concentration"] = [
        {"top_percent": percent, "seller_count": (len(sellers) * percent + 99) // 100,
         "active_seller_count": len(sellers),
         "gmv": sellers[(len(sellers) * percent + 99) // 100 - 1]["cumulative_gmv"],
         "gmv_share": ratio(sellers[(len(sellers) * percent + 99) // 100 - 1]["cumulative_gmv"], total)}
        for percent in TOP_FRACTIONS
    ]
    tables["seller_quantiles"] = [
        {"percentile": percent, "gmv_brl": rounded(quantile([s["gmv"] for s in sellers], Decimal(percent) / 100), CENT),
         "orders": rounded(quantile([s["order_count"] for s in sellers], Decimal(percent) / 100))}
        for percent in (25, 50, 75, 90, 95)
    ]
    for month in tables["monthly_concentration"]:
        for percent in TOP_FRACTIONS:
            month[f"top{percent:02d}_share"] = ratio(month[f"top{percent:02d}_gmv"], month["gmv"])


def write_tables(tables, directory):
    hashes = {}
    for name, rows in tables.items():
        if not rows:
            raise ValueError(f"空结果：{name}")
        path = directory / f"{name}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        hashes[path.name] = {"rows": len(rows), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    return hashes


def main():
    parser = argparse.ArgumentParser(description="Olist 阶段 2 平台整体经营分析")
    parser.add_argument("--project-dir", type=Path, default=ROOT)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--figures-dir", type=Path)
    args = parser.parse_args()
    project = args.project_dir.resolve()
    output = (args.output_dir or project / "data/processed/phase2").resolve()
    figures = (args.figures_dir or project / "reports/figures/phase2").resolve()
    server, tables = query_project(project)
    derive(tables)
    accepted = project / "data/processed/phase1_accepted"
    checks = validate(tables, accepted)
    from src.phase2_charts import render
    output.mkdir(parents=True, exist_ok=True)
    figures.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".phase2-", dir=output) as temp_data, TemporaryDirectory(
        prefix=".phase2-", dir=figures
    ) as temp_figures:
        data_path, figure_path = Path(temp_data), Path(temp_figures)
        fingerprints = write_tables(tables, data_path)
        render(tables, figure_path)
        charts = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(figure_path.glob("*.png"))}
        evidence = {"server": server, "window": [str(day) for day in WINDOW], "checks": checks,
                    "accepted_evidence_sha256": hashlib.sha256((accepted / "phase1_run.json").read_bytes()).hexdigest(),
                    "result_tables": fingerprints, "figures": charts}
        evidence_path = data_path / "phase2_run.json"
        evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for path in sorted(figure_path.iterdir()):
            path.replace(figures / path.name)
        for name in fingerprints:
            (data_path / name).replace(output / name)
        evidence_path.replace(output / evidence_path.name)
    print(f"通过 {len(checks)} 组校验，输出 {len(fingerprints)} 张结果表和 {len(charts)} 张图。")


if __name__ == "__main__":
    main()
