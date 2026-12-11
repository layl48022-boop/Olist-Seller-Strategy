"""Phase 4: freeze historical lists, then replay and evaluate mature outcomes read-only."""

import argparse
import csv
from datetime import date, timedelta
from hashlib import file_digest
import json
from pathlib import Path

from src.build_phase3 import audit_snapshot, query
from src.db_connection import check_mysql, mysql_engine
from src.phase3_features import cents, describe_sellers, frame, prepare_orders
from src.phase3_risk import assign, calibrate, labels_for
from src.phase4_evaluation import evaluate, freeze_decisions, marginal_coverage, summarize_label_states
from src.phase4_experiment import experiment_tables
from src.phase4_simulation import simulate
from src.phase4_strategy import strategy_tables
from tests.phase4_validation import require, validate_evaluation, validate_maturity, validate_strategy_and_models, verify_freeze

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n").encode("utf-8")


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_tables(path, tables):
    artifacts = {}
    for name, rows in tables.items():
        require(bool(rows), f"Cannot export an empty evidence table: {name}")
        file = path / f"{name}.csv"
        with file.open("w", encoding="utf-8-sig", newline="") as stream:
            output = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
            output.writeheader()
            output.writerows(rows)
        artifacts[file.name] = {"sha256": digest(file), "rows": len(rows)}
    return artifacts


def load_sql(directory):
    statements = {}
    for file in sorted(directory.glob("*.sql")):
        marker, lines = None, []
        for raw in file.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if line.startswith("-- result: "):
                require(marker is None, f"SQL statement not terminated: {file}")
                marker = line.removeprefix("-- result: ")
            elif line and not line.startswith("--"):
                require(marker is not None, f"SQL statement lacks result name: {file}")
                lines.append(line)
                if line.endswith(";"):
                    statements[marker] = "\n".join(lines).removesuffix(";")
                    marker, lines = None, []
        require(marker is None, f"SQL statement not terminated: {file}")
    return statements


def preflight(project):
    base = project / "data/processed/phase3"
    manifest = base / "phase3_run.json"
    evidence = json.loads(manifest.read_bytes())
    p3_file = project / "config/phase3_windows.json"
    cfg = json.loads(p3_file.read_bytes())
    policy = json.loads((ROOT / "config/phase4_policy.json").read_bytes())
    cutoffs = policy["windows"]
    require(evidence["windows"] == cfg and evidence["configuration_sha256"] == digest(p3_file),
            "Accepted Phase 3 config fingerprint.")
    require(cfg["validation"] == [cutoffs["internal"]] and cfg["candidate_snapshot"] == cutoffs["case_snapshot"]
            and cfg["reserved_test"] == [cutoffs["holdout"]] and cfg["lookback_days"] == policy["lookbacks"],
            "Phase 4 uses the accepted internal, case and holdout windows.")
    start = date.fromisoformat(cutoffs["holdout"])
    label_end = start + timedelta(days=cfg["label_days"])
    maturity = label_end + timedelta(days=cfg["maturity_days"])
    require((str(label_end), str(maturity)) ==
            (cutoffs["holdout_label_end_exclusive"], cutoffs["holdout_maturity_exclusive"])
            and str(maturity) <= cfg["analysis_data_cutoff_exclusive"], "Holdout label maturity.")
    for key in ("feature_cutoffs_queried", "label_cutoffs_queried"):
        require(not set(cfg["reserved_test"]).intersection(evidence[key]), "Phase 3 holdout was unused.")
    require(len(evidence["result_tables"]) == 31 and len(evidence["figures"]) == 11,
            "Accepted Phase 3 artifact count.")
    for name, item in evidence["result_tables"].items():
        require(digest(base / name) == item["sha256"], f"Accepted phase 3 CSV fingerprint: {name}")
    for name, fingerprint in evidence["figures"].items():
        require(digest(project / "reports/figures/phase3" / name) == fingerprint, f"Accepted phase 3 chart: {name}")
    canonical = project / "sql/06_order_snapshot.sql"
    require(digest(canonical) == evidence["canonical_snapshot_sha256"], "Canonical point-in-time SQL unchanged.")
    return base, manifest, cfg, policy, canonical


def get_history(db, sql, cfg, policy):
    windows = policy["windows"]
    profiles, audits = {}, []
    for day in [*cfg["development"], windows["internal"], windows["case_snapshot"], windows["holdout"]]:
        print(f"Historical feature snapshot {day}", flush=True)
        db.exec_driver_sql("SET @feature_cutoff=%s", (day,))
        orders = prepare_orders(query(db, sql["snapshot_orders"]))
        audit = audit_snapshot(orders, day)
        require(not any(value for key, value in audit.items() if key.startswith("non_strict_"))
                and not audit["completion_without_signature"], f"Point-in-time feature audit: {day}")
        audits.append(audit)
        items = frame(query(db, sql["historical_item_structure"]))
        items["gmv_cents"] = items["gmv"].map(cents)
        profiles[day] = describe_sellers(orders, items, day, cfg["lookback_days"], "asof")
    development = [row for day in cfg["development"] for row in profiles[day]]
    calibration = calibrate(development, cfg)
    scored = {day: assign(rows, calibration, cfg)[0] for day, rows in profiles.items()}
    return scored, audits, calibration[-1]


def verify_previous_outputs(base, by_day, benchmarks, policy):
    previous = {(r["as_of"], r["seller_id"]): r for r in read(base / "seller_layers.csv")}
    fields = ("tier", "value_score", "value_threshold", "value_is_high", "peer_key", "handoff_benchmark",
              "low_review_benchmark", "handoff_wilson_low", "review_wilson_low", "risk_signal_score",
              "w90_gmv", "w90_orders", "w90_handoff_n", "w90_handoff_events", "w90_review_n", "w90_low_review_events")
    compared = 0
    for day, rows in by_day.items():
        if day == policy["windows"]["holdout"]:
            continue
        require({r["seller_id"] for r in rows} == {seller for start, seller in previous if start == day}, "Phase 3 keys.")
        for row in rows:
            expected = previous[day, row["seller_id"]]
            for field in fields:
                require(("" if row[field] is None else str(row[field])) == expected[field],
                        f"Accepted layer or feature changed: {day}, {field}")
            compared += 1
    reference = read(base / "peer_benchmarks.csv")
    require(len(reference) == len(benchmarks) and all(
        {key: str(value) for key, value in new.items()} == old for new, old in zip(benchmarks, reference, strict=True)
    ), "Calibrated peer benchmarks match Phase 3.")
    return compared


def freeze_files(path, project, cfg, policy, manifest, canonical, history, audits, frozen, checks):
    windows = policy["windows"]
    tables = {**frozen, "snapshot_visibility_checks": audits,
              "holdout_seller_profiles": history[windows["holdout"]]}
    meta = write_tables(path, tables)
    sources = [(ROOT, "config/phase4_policy.json"), (ROOT, "src/build_phase4.py"), (ROOT, "src/phase4_evaluation.py"),
               (project, "config/phase3_windows.json"), (project, "sql/06_order_snapshot.sql"),
               (project, "sql/phase3/01_seller_features.sql"), (project, "sql/phase3/06_seller_risk.sql"),
               (project, "src/phase3_risk.py"), (project, "src/phase3_features.py")]
    sources.extend((ROOT, f"sql/phase4/{item.name}") for item in sorted((ROOT / "sql/phase4").glob("*.sql")))
    proof = {
        "phase": 4, "status": "frozen_before_future_labels", "windows": windows, "policy": policy,
        "locked_source_sha256": {name: digest(root / name) for root, name in sources},
        "accepted_phase3_run_sha256": digest(manifest), "canonical_point_in_time_sql_sha256": digest(canonical),
        "frozen_phase3_value_threshold": history[windows["holdout"]][0]["value_threshold"],
        "frozen_phase3_quality_minimum": cfg["quality"]["minimum_orders_each_signal"],
        "checks_before_future_labels": checks, "files": meta,
    }
    receipt = path / "decision_freeze.json"
    receipt.write_bytes(encoded(proof))
    return receipt, meta


def check_frozen_receipt(receipt, reference):
    require(receipt.resolve() != reference.resolve(), "Read the independent pre-label reference.")
    require(receipt.read_bytes() == reference.read_bytes(), "Decisions and source fingerprints differ from the pre-label reference.")
    frozen = json.loads(receipt.read_bytes())
    for name, entry in frozen["files"].items():
        current = receipt.parent / name
        prior = reference.parent / name
        require(digest(current) == digest(prior) == entry["sha256"], f"Frozen file differs: {name}")
    return digest(receipt)


def get_outcomes(db, sql, history, cfg):
    rows, platform, observed = [], {}, {}
    for day, sellers in history.items():
        start = date.fromisoformat(day)
        end = start + timedelta(days=cfg["label_days"])
        maturity = end + timedelta(days=cfg["maturity_days"])
        print(f"Future label query after freeze: {day}..{end} (maturity {maturity})", flush=True)
        db.exec_driver_sql("SET @feature_cutoff=%s, @label_start=%s, @label_end=%s", (maturity, start, end))
        observed[day] = query(db, sql["matured_outcomes"])
        platform[day] = {key: int(v) for key, v in query(db, sql["platform_future_handoff"])[0].items()}
        rows.extend(labels_for(sellers, observed[day], start, end, maturity, cfg))
    return rows, platform, observed


def previous_internal_results(base, labels, evaluation, internal):
    expected = {row["seller_id"]: row for row in read(base / "future_labels_development_validation.csv")
                if row["as_of"] == internal}
    results = [row for row in labels if str(row["as_of"]) == internal]
    require(len(results) == len(expected), "Same known internal label population.")
    for row in results:
        prior = expected[row["seller_id"]]
        for name in ("label_state", "high_future_handoff_risk", "handoff_n", "handoff_events"):
            require(("" if row[name] is None else str(row[name])) == prior[name], f"Internal label changed: {name}")
    mapping = {"raw_handoff": "historical_raw_handoff", "handoff_wilson": "handoff_wilson_peer_excess",
               "combined_wilson": "wilson_peer_excess"}
    previously = {row["rule"]: row for row in read(base / "operational_risk_comparison.csv")}
    for row in evaluation["strategy_evaluation"]:
        if row["as_of"] == internal and row["pool"] == "dual" and row["budget"] == "pct_10" and row["method"] in mapping:
            before = previously[mapping[row["method"]]]
            for current, old in (("selected_sellers", "k"), ("evaluable", "selected_label_evaluable"),
                                 ("confirmed_hits", "confirmed_hits"), ("future_late_orders", "selected_future_handoff_events"),
                                 ("future_eligible_handoffs", "selected_future_handoff_n")):
                require(row[current] == int(before[old]), f"Same internal operational metric: {current}")
    return "PASS"


def development_labels(base, cfg):
    data = []
    for row in read(base / "future_labels_development_validation.csv"):
        if row["as_of"] in cfg["development"]:
            data.append({**row, "handoff_n": int(row["handoff_n"]), "handoff_events": int(row["handoff_events"])})
    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--project-dir", type=Path, default=ROOT)
    cli.add_argument("--output-dir", type=Path, required=True)
    cli.add_argument("--figures-dir", type=Path)
    cli.add_argument("--freeze-only", action="store_true")
    cli.add_argument("--freeze-reference", type=Path)
    args = cli.parse_args()
    if not args.freeze_only and (not args.freeze_reference or not args.figures_dir):
        cli.error("Full evaluation requires --freeze-reference and --figures-dir.")
    project = args.project_dir.resolve()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    require(not any(output.iterdir()), "Choose an empty output directory to protect finalized evidence.")
    base, manifest, cfg, policy, canonical = preflight(project)
    p3 = load_sql(project / "sql/phase3")
    p4 = load_sql(ROOT / "sql/phase4")
    sql = {**p4, **{name: p3[name] for name in ("snapshot_orders", "matured_outcomes")}}
    snapshot = canonical.read_text(encoding="utf-8-sig").strip().removesuffix(";")
    sql = {key: value.replace("__ORDER_SNAPSHOT__", snapshot) for key, value in sql.items()}
    windows = policy["windows"]
    engine = mysql_engine(project)
    try:
        with engine.connect() as db:
            server = check_mysql(db)
            require(server["database"] == "olist_strategy" and server["version"].startswith("8.4."), "Expected formal MySQL 8.4.")
            db.commit()
            db.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            db.exec_driver_sql("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
            history, audits, benchmarks = get_history(db, sql, cfg, policy)
            prior_count = verify_previous_outputs(base, history, benchmarks, policy)
            for_eval = {day: history[day] for day in (windows["internal"], windows["holdout"])}
            frozen = freeze_decisions(for_eval, policy)
            checks = verify_freeze(for_eval, frozen, policy, cfg)
            checks["accepted_phase3_features_benchmarks_and_artifacts"] = "PASS"
            checks["strict_feature_availability"] = "PASS"
            receipt, files = freeze_files(output, project, cfg, policy, manifest, canonical, history, audits, frozen, checks)
            print(f"Frozen before any label query: {digest(receipt)}", flush=True)
            if args.freeze_only:
                return
            freeze_sha = check_frozen_receipt(receipt, args.freeze_reference)
            checks["prelabel_freeze_matches_reference"] = "PASS"
            labels, platform, observed = get_outcomes(db, sql, for_eval, cfg)
            db.exec_driver_sql("SET @feature_cutoff=%s", (windows["case_snapshot"],))
            case_orders = query(db, sql["may_case_orders"])
    finally:
        engine.dispose()

    checks["matured_label_states_and_independent_platform_denominator"] = validate_maturity(labels, observed, platform, cfg)
    evaluation = evaluate(frozen, labels, platform, policy)
    checks.update(validate_evaluation(frozen, evaluation, platform, policy))
    checks["phase3_internal_operational_results_reproduced"] = previous_internal_results(
        base, labels, evaluation, windows["internal"])
    strategy = strategy_tables(history[windows["case_snapshot"]], case_orders, policy)
    simulation = simulate(evaluation["strategy_evaluation"], policy)
    experiment = experiment_tables([row for day in cfg["development"] for row in history[day]],
                                   development_labels(base, cfg), history[windows["holdout"]], policy)
    checks.update(validate_strategy_and_models(strategy, simulation, experiment, policy))
    label_summary = summarize_label_states(labels, for_eval, platform, observed)
    future_rows = [{"as_of": day, **r} for day, result in observed.items() for r in result]
    tables = {
        **evaluation, **strategy, **simulation, **experiment,
        "internal_labels": [r for r in labels if str(r["as_of"]) == windows["internal"]],
        "holdout_labels": [r for r in labels if str(r["as_of"]) == windows["holdout"]],
        "label_distribution": label_summary, "future_observed_seller_outcomes": future_rows,
        "budget_marginal_coverage": marginal_coverage(evaluation["strategy_evaluation"], policy),
    }
    files.update(write_tables(output, tables))

    from src.phase4_charts import render

    args.figures_dir.mkdir(exist_ok=True, parents=True)
    require(not any(args.figures_dir.iterdir()), "Choose an empty figures directory.")
    render(tables, args.figures_dir, policy)
    figure_files = {path.name: digest(path) for path in sorted(args.figures_dir.glob("*.png"))}
    evidence = {
        "server": server, "transaction": "REPEATABLE READ / consistent snapshot / READ ONLY",
        "accepted_phase3_tables_verified": 31, "accepted_phase3_figures_verified": 11,
        "accepted_phase3_merchant_rows_compared": prior_count, "accepted_phase3_run_sha256": digest(manifest),
        "configuration_sha256": digest(ROOT / "config/phase4_policy.json"), "prelabel_freeze_sha256": freeze_sha,
        "ordered_protocol": ["read_historical_snapshots", "export_only_historical_ranks_and_lists",
                             "verify_against_independent_prelabel_freeze", "query_internal_and_holdout_labels",
                             "evaluate_fixed_lists"],
        "feature_cutoffs_queried": list(history), "label_cutoffs_queried": list(observed),
        "policy": policy, "checks": checks, "result_tables": files, "figures": figure_files,
    }
    (output / "phase4_run.json").write_bytes(encoded(evidence))
    print(f"Phase 4 complete: {len(checks)} checks, {len(files)} CSVs, {len(figure_files)} figures", flush=True)


if __name__ == "__main__":
    main()
