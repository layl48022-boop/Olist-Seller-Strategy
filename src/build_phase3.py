"""Run the Phase 3 descriptive and fixed-window point-in-time merchant study."""

import argparse
import csv
from datetime import date,timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from src.db_connection import check_mysql,mysql_engine
from src.phase3_diagnostics import fulfillment,head_stability,productivity,textiles
from src.phase3_features import cents,cohorts,describe_sellers,frame,prepare_orders
from src.phase3_risk import (
    assign, calibrate, composition, counts, evaluate_operational, independent_quality_tables,
    internal_check, labels_for, migration, operational_rank, sensitivity, wilson,
)
from tests.phase3_validation import load, validate, validate_risk_revision


ROOT=Path(__file__).resolve().parents[1]


def read_statements():
    results={}
    for file in sorted((ROOT/"sql/phase3").glob("*.sql")):
        label=None
        sql=[]
        for line in file.read_text(encoding="utf-8-sig").splitlines():
            line=line.strip()
            if line.startswith("-- result:"):
                if label or sql:
                    raise ValueError(f"Unterminated SQL: {file.name}")
                label=line.split(":",1)[1].strip()
            elif line and not line.startswith("--"):
                sql.append(line)
                if line.endswith(";"):
                    results[label]="\n".join(sql).removesuffix(";")
                    label=None
                    sql=[]
        if label or sql:
            raise ValueError(f"Unterminated SQL: {file.name}")
    return results


def query(db,sql):
    return [dict(r) for r in db.exec_driver_sql(sql,execution_options={"no_parameters":True}).mappings()]


def frozen_config():
    file=ROOT/"config/phase3_windows.json"
    cfg=json.loads(file.read_text(encoding="utf-8"))
    development=list(map(date.fromisoformat,cfg["development"]))
    validation=list(map(date.fromisoformat,cfg["validation"]))
    reserved=list(map(date.fromisoformat,cfg["reserved_test"]))
    candidate=date.fromisoformat(cfg["candidate_snapshot"])
    span=timedelta(days=cfg["label_days"]+cfg["maturity_days"])
    cutoff=date.fromisoformat(cfg["analysis_data_cutoff_exclusive"])
    if not (development==sorted(set(development)) and validation==sorted(set(validation))
            and max(development)+span<=min(validation)
            and max(validation)+span<=candidate<min(reserved) and max(reserved)+span<=cutoff):
        raise ValueError("Frozen development, validation and reserved test boundaries overlap.")
    if cfg["scope"]["description_end"]!="2018-08-01" or cfg["lookback_days"]!=[30,60,90]:
        raise ValueError("Descriptive source boundary and expected feature columns must match the configuration.")
    return cfg,sha256(file.read_bytes()).hexdigest()


def get_data(project,cfg):
    sql=read_statements()
    canonical=(ROOT/"sql/06_order_snapshot.sql").read_text(encoding="utf-8").strip().removesuffix(";")
    standard={key:value for key,value in sql.items() if "__ORDER_SNAPSHOT__" not in value}
    snapshot=sql["snapshot_orders"].replace("__ORDER_SNAPSHOT__",canonical)
    labels=sql["matured_outcomes"].replace("__ORDER_SNAPSHOT__",canonical)
    engine=mysql_engine(project)
    try:
        with engine.connect() as db:
            server=check_mysql(db)
            if server["database"]!="olist_strategy":
                raise ValueError("Phase 3 expects the accepted project schema olist_strategy.")
            db.commit()
            db.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            db.exec_driver_sql("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
            raw={}
            for name,statement in standard.items():
                print(f"MySQL {name}",flush=True)
                raw[name]=query(db,statement)
            snapshots={}
            outcomes={}
            for value in [*cfg["development"],*cfg["validation"],cfg["candidate_snapshot"]]:
                if value in cfg["reserved_test"]:
                    raise AssertionError("Reserved test must not be queried.")
                print(f"MySQL snapshot {value}",flush=True)
                db.exec_driver_sql("SET @feature_cutoff=%s",(value,))
                observations=prepare_orders(query(db,snapshot))
                snapshots[value]=observations
                if value in cfg["development"]+cfg["validation"]:
                    start=date.fromisoformat(value)
                    end=start+timedelta(days=cfg["label_days"])
                    mature=end+timedelta(days=cfg["maturity_days"])
                    db.exec_driver_sql("SET @feature_cutoff=%s,@label_start=%s,@label_end=%s",(mature,start,end))
                    outcomes[value]=(query(db,labels),start,end,mature)
            return server,raw,snapshots,outcomes
    finally:
        engine.dispose()


def audit_snapshot(snapshot,cutoff):
    boundary=pd.Timestamp(cutoff)
    result={"as_of":cutoff,"seller_orders":len(snapshot),"verified_completed":int(snapshot["completed"].sum()),
            "observed_independent_handoffs":int(snapshot["independent_handoff_late"].count()),
            "observed_handoffs_without_completed_signature":int(
                (snapshot["independent_handoff_late"].notna() & snapshot["completed"].ne(1)).sum())}
    for field in ("purchased_at","completed_at","visible_handoff_at","review_available_at"):
        times=pd.to_datetime(snapshot[field])
        result["max_"+field]=times.max()
        result["non_strict_"+field]=int(times.ge(boundary).sum())
    result["completion_without_signature"]=int((snapshot["completed"].eq(1)&snapshot["completed_at"].isna()).sum())
    return result


def derive(project,cfg,raw,snapshots,outcomes):
    print("Building whole-history and strict-cutoff profiles",flush=True)
    items=frame(raw["item_structure"])
    items["gmv_cents"]=items["gmv"].map(cents)
    history=prepare_orders(raw["history_orders"])
    scope=cfg["scope"]
    descriptive=describe_sellers(history,items,scope["description_end"],cfg["lookback_days"],"descriptive")
    timed={}
    audits=[]
    for day,snapshot in snapshots.items():
        timed[day]=describe_sellers(snapshot,items,day,cfg["lookback_days"],"asof")
        audits.append(audit_snapshot(snapshot,day))
    dev=[row for day in cfg["development"] for row in timed[day]]
    calibration=calibrate(dev,cfg)
    tiers={day:assign(rows,calibration,cfg)[0] for day,rows in timed.items()}
    all_tiers=[row for rows in tiers.values() for row in rows]
    scoring_date=cfg["candidate_snapshot"]
    scored=tiers[scoring_date]
    effects,ranks=sensitivity(timed[scoring_date],scored,calibration,cfg)
    frozen = {day: operational_rank(tiers[day]) for day in cfg["validation"]}
    label_rows=[]
    internal=[]
    for day,(rows,start,end,mature) in outcomes.items():
        target=labels_for(tiers[day],rows,start,end,mature,cfg)
        label_rows.extend(target)
        if day in cfg["validation"]:
            internal.extend(internal_check(tiers[day],target))
    printed=[]
    selected=sorted((x for x in scored if x["tier"]=="B"),
                    key=lambda x:(-x["risk_signal_score"],-x["w90_gmv"],x["seller_id"]))
    keep=("seller_id","as_of","main_category","tier","w30_gmv","w30_orders","w90_gmv","w90_orders","w90_handoff_n",
          "w90_handoff_events","w90_handoff_rate","w90_late_n","w90_delivery_late_rate","w90_review_n","w90_low_review_events",
          "w90_low_review_rate","w90_review_coverage","peer_key","peer_sellers","handoff_benchmark","low_review_benchmark",
          "handoff_wilson_low","review_wilson_low","value_score","risk_signal_score","risk_reasons","recent_30d_handoff_change")
    for i,row in enumerate(selected,1):
        printed.append({"candidate_rank":i,**{key:row[key] for key in keep},
                        "suggested_diagnosis":"compare_handoff_and_route_by_same_category_and_sample_size",
                        "limitation":"order_level_handoff_proxy; no causal attribution; no historical catalog versions"})
    print("Building lifecycle and fulfillment diagnostics",flush=True)
    daily,monthly,eligible=cohorts(history,raw["seller_first_trade"],scope["candidate_month_start"],scope["description_end"])
    head,moves=head_stability(history,items)
    delivered,groups,reviews,shifts=fulfillment(raw["fulfillment_orders"],raw["seller_trade_value_anchor"],raw["review_timing"],wilson)
    data={
        "seller_history_profile":descriptive,"seller_asof_features":[r for rr in timed.values() for r in rr],
        "snapshot_visibility_checks":audits,"seller_layers":all_tiers,"seller_layer_metrics":[r for a in tiers.values() for r in counts(a)],
        "seller_layer_migration":migration(all_tiers,cfg["development"]),"seller_layer_structure":composition(scored),
        "peer_benchmarks":calibration[-1],"layer_sensitivity":effects,"candidate_sensitivity":ranks,
        "future_labels_development_validation":label_rows,"validation_only_risk_comparison":internal,
        "risk_candidates":printed,"cohort_by_day":daily,"cohort_by_month":monthly,"cohort_day_seller_evidence":eligible,
        "head_stability":head,"head_rank_moves":moves,"fulfillment_groups":groups,"review_associations":reviews,
        "late_episode_decomposition":shifts,"textile_seller_cohorts":textiles(history,items,delivered),
        **productivity(raw["seller_month_may_july"],history,items),
    }
    checks=validate(data,delivered,project,cfg)
    additional, revision_checks = risk_revision_tables(all_tiers, label_rows, frozen, printed, cfg)
    return {**data, **additional}, checks, revision_checks


RISK_REVISION_TABLES = (
    "operational_risk_comparison", "operational_risk_roster",
    "seller_independent_quality_signals", "u_layer_quality_audit",
)


def risk_revision_tables(history, labels, frozen, b_sellers, cfg):
    comparison, roster = [], []
    for day, ranks in frozen.items():
        metrics, evidence = evaluate_operational(ranks, [row for row in labels if str(row["as_of"]) == day])
        comparison.extend(metrics)
        roster.extend(evidence)
    signals, audit = independent_quality_tables(history, cfg["candidate_snapshot"])
    data = dict(zip(RISK_REVISION_TABLES, (comparison, roster, signals, audit)))
    return data, validate_risk_revision(history, labels, data, b_sellers, cfg)


def typed_rows(rows, integer_fields, float_fields, decimal_fields=()):
    converters = {
        **dict.fromkeys(integer_fields, int), **dict.fromkeys(float_fields, float),
        **dict.fromkeys(decimal_fields, Decimal),
    }
    return [{**row, **{key: cast(row[key]) if row[key] else None for key, cast in converters.items()}}
            for row in rows]


def revision_evidence(files, checks, mode, cfg):
    return {
        "mode": mode,
        "ranking_cutoffs": cfg["validation"],
        "candidate_pool": "historical_dual_sample_sufficient",
        "top_k": "ceil(n * 0.10)",
        "tie_breaker": "seller_id_ascending",
        "sequence": ["history_only_ranking", "freeze_roster", "match_future_labels"],
        "conditional_comparison_preserved": "validation_only_risk_comparison.csv",
        "input_sha256": {name: files[name]["sha256"] for name in
                         ("seller_layers.csv", "future_labels_development_validation.csv", "risk_candidates.csv")},
        "checks": checks,
        "added_result_tables": {f"{name}.csv": files[f"{name}.csv"] for name in RISK_REVISION_TABLES},
    }


def run_risk_revision(project, destination, cfg, config_hash):
    """Rebuild only the revision from the checked Phase 3 CSV exports."""
    source = project / "data/processed/phase3"
    report = json.loads((source / "phase3_run.json").read_text(encoding="utf-8"))
    expected_features = cfg["development"] + cfg["validation"] + [cfg["candidate_snapshot"]]
    expected_labels = cfg["development"] + cfg["validation"]
    if (report["configuration_sha256"] != config_hash or report["windows"] != cfg
            or report["feature_cutoffs_queried"] != expected_features
            or report["label_cutoffs_queried"] != expected_labels):
        raise ValueError("Phase 3 exports do not match the permitted feature and label cutoffs.")

    base_files = {name: item for name, item in report["result_tables"].items()
                  if name not in {f"{table}.csv" for table in RISK_REVISION_TABLES}}
    history_path = source / "seller_layers.csv"
    if sha256(history_path.read_bytes()).hexdigest() != base_files[history_path.name]["sha256"]:
        raise ValueError(f"Base export fingerprint mismatch: {history_path.name}")

    history = typed_rows(load(history_path),
                         ("quality_minimum", "w90_orders", "value_is_high", "w90_handoff_n",
                          "w90_handoff_events", "w90_review_n", "w90_low_review_events"),
                         ("w90_handoff_rate", "handoff_wilson_low", "handoff_benchmark", "review_wilson_low",
                          "low_review_benchmark", "risk_signal_score"), ("w90_gmv",))
    frozen = {day: operational_rank([row for row in history if row["as_of"] == day])
              for day in cfg["validation"]}
    for name, item in base_files.items():
        if sha256((source / name).read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError(f"Base export fingerprint mismatch: {name}")

    labels = typed_rows(load(source / "future_labels_development_validation.csv"),
                        ("high_future_handoff_risk", "future_observed_orders", "matured_single_completed",
                         "handoff_n", "handoff_events"), ("handoff_benchmark",))
    tables, checks = risk_revision_tables(history, labels, frozen, load(source / "risk_candidates.csv"), cfg)

    destination.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(prefix=".phase3-risk-", dir=destination) as temp:
        stage = Path(temp)
        added = write_tables(tables, stage)
        report["result_tables"] = {**base_files, **added}
        revision = revision_evidence(report["result_tables"], checks, "existing_exports_only", cfg)
        revision["preserved_result_tables"] = len(base_files)
        revision["database_queries"] = 0
        report["risk_evaluation_revision"] = revision
        manifest = stage / "phase3_run.json"
        manifest.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for name in [*added, manifest.name]:
            (stage / name).replace(destination / name)
    print(f"Verified {len(checks)} risk revision test groups and {len(added)} supplemental tables. "
          f"Preserved {len(base_files)} base export fingerprints. Database queries: 0.")


def write_tables(tables,path):
    output={}
    for key,rows in tables.items():
        file=path/f"{key}.csv"
        names=list(rows[0])
        with file.open("w",encoding="utf-8-sig",newline="") as stream:
            csvfile=csv.DictWriter(stream,fieldnames=names,lineterminator="\n")
            csvfile.writeheader()
            csvfile.writerows(rows)
        output[file.name]={"rows":len(rows),"sha256":sha256(file.read_bytes()).hexdigest()}
    return output


def main():
    cli=argparse.ArgumentParser(description="Olist Phase 3")
    cli.add_argument("--project-dir",type=Path,default=ROOT)
    cli.add_argument("--output-dir",type=Path)
    cli.add_argument("--figures-dir",type=Path)
    cli.add_argument("--risk-revision-only", action="store_true", help="Only rebuild the supplemental risk CSVs and evidence from existing exports")
    options=cli.parse_args()
    project=options.project_dir.resolve()
    cfg,digest=frozen_config()
    out=options.output_dir or project/"data/processed/phase3"
    if options.risk_revision_only:
        run_risk_revision(project, out, cfg, digest)
        return
    server,raw,snapshots,outcomes=get_data(project,cfg)
    tables,checks,revision_checks=derive(project,cfg,raw,snapshots,outcomes)
    from src.phase3_charts import render
    figs=options.figures_dir or project/"reports/figures/phase3"
    out.mkdir(exist_ok=True,parents=True)
    figs.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(prefix=".phase3-",dir=out) as temp, TemporaryDirectory(prefix=".phase3-",dir=figs) as temp_fig:
        files=write_tables(tables,Path(temp))
        render(tables,Path(temp_fig),cfg)
        charts={p.name:sha256(p.read_bytes()).hexdigest() for p in sorted(Path(temp_fig).glob("*.png"))}
        source=project/"data/processed/phase2/phase2_run.json"
        evidence={"server":server,"configuration_sha256":digest,"windows":cfg,
                  "canonical_snapshot_sha256":sha256((ROOT/"sql/06_order_snapshot.sql").read_bytes()).hexdigest(),
                  "phase2_evidence_sha256":sha256(source.read_bytes()).hexdigest(),
                  "label_cutoffs_queried":list(outcomes),"feature_cutoffs_queried":list(snapshots),
                  "checks":checks,"result_tables":files,"figures":charts,
                  "risk_evaluation_revision":revision_evidence(files, revision_checks, "full_build", cfg)}
        (Path(temp)/"phase3_run.json").write_text(json.dumps(evidence,ensure_ascii=False,indent=2,default=str)+"\n",encoding="utf-8")
        for name in [*files,"phase3_run.json"]:
            (Path(temp)/name).replace(out/name)
        for name in charts:
            (Path(temp_fig)/name).replace(figs/name)
    print(f"Verified {len(checks) + len(revision_checks)} test groups, {len(files)} result tables and {len(charts)} charts.")


if __name__=="__main__":
    main()
