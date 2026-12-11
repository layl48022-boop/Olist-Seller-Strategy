"""Build and reconcile the Olist project database using MySQL."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
from sqlalchemy.exc import SQLAlchemyError

from src.db_connection import check_mysql, mysql_engine
from src.import_data import ARCHIVE_NAME, ARCHIVE_SHA256, load_raw_tables, prepare_sources, source_summary
from tests.phase1_validation import profile_sources, validate_against_csv


CODE_ROOT = Path(__file__).resolve().parents[1]
SQL_FILES = (
    "00_create_database.sql",
    "01_data_cleaning.sql",
    "02_build_fact_tables.sql",
    "03_build_seller_tables.sql",
    "04_business_metrics.sql",
    "05_data_validation.sql",
)
CORE_TABLES = ("fact_orders", "fact_order_items", "seller_order", "seller_month")
EXPORTS = {
    "month_calendar": "purchase_month",
    "platform_month": "purchase_month",
    "seller_month": "seller_id, purchase_month",
}


def sql_steps():
    """Read one semicolon-terminated statement at a time from the marked SQL files."""

    for name in SQL_FILES:
        section = "ddl"
        result = None
        lines = []
        for line in (CODE_ROOT / "sql" / name).read_text(encoding="utf-8-sig").splitlines():
            cleaned = line.strip()
            if cleaned.startswith("-- phase1:"):
                if lines:
                    raise ValueError(f"{name}: 段落标记不能位于 SQL 语句内。")
                section = cleaned.split(":", 1)[1].strip()
                if section not in {"ddl", "refresh", "query"}:
                    raise ValueError(f"{name}: 未识别 SQL 段落 {section}。")
            elif cleaned.startswith("-- result:"):
                if lines:
                    raise ValueError(f"{name}: 结果标记不能位于 SQL 语句内。")
                result = cleaned.split(":", 1)[1].strip()
            elif cleaned and not cleaned.startswith("--"):
                lines.append(line)
                if cleaned.endswith(";"):
                    yield section, result, "\n".join(lines).rstrip()[:-1]
                    lines = []
                    result = None
        if lines or result:
            raise ValueError(f"{name}: SQL 语句没有终止，或结果标记未绑定。")


def run_sql(connection, statement):
    # DATE_FORMAT uses literal percent signs, not PyMySQL parameter placeholders.
    return connection.exec_driver_sql(statement, execution_options={"no_parameters": True})


def collect_results(connection, steps):
    results = {}
    for section, label, sql in steps:
        if section != "query":
            continue
        if not label or label in results:
            raise ValueError("每条质检 SQL 需要独立的结果名称。")
        results[label] = [dict(row) for row in run_sql(connection, sql).mappings()]
    checks = results.get("critical_checks", [])
    if len(checks) != 1 or not checks[0]:
        raise RuntimeError("质检 SQL 必须返回一行关键检查计数。")
    failures = {key: value for key, value in checks[0].items() if value != 0}
    if failures:
        raise RuntimeError(f"SQL 关键质量检查失败：{failures}")
    return results


def export_tables(connection, folder):
    summaries = {}
    for table, order in EXPORTS.items():
        frame = pd.read_sql_query(f"SELECT * FROM {table} ORDER BY {order}", connection, coerce_float=False)
        target = folder / f"{table}.csv"
        frame.to_csv(target, index=False, encoding="utf-8-sig", lineterminator="\n")
        with target.open("rb") as file:
            summaries[target.name] = {
                "row_count": len(frame),
                "sha256": hashlib.file_digest(file, "sha256").hexdigest(),
            }
    return summaries


def build(project_dir, sources, profile, folder, verify_only):
    steps = list(sql_steps())
    engine = mysql_engine(project_dir)
    try:
        with engine.connect() as connection:
            server = check_mysql(connection)
            server["schema_objects_before"] = connection.exec_driver_sql(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()"
            ).scalar_one()
            lock = "olist_phase1_" + hashlib.sha256(server["database"].encode()).hexdigest()[:24]
            held = connection.exec_driver_sql("SELECT GET_LOCK(%s, 10)", (lock,)).scalar_one()
            if held != 1:
                raise RuntimeError("无法取得此项目库的运行锁，请等待另一次执行结束。")
            connection.commit()
            try:
                if not verify_only:
                    for section, _, statement in steps:
                        if section == "ddl":
                            run_sql(connection, statement)
                    connection.commit()

                with connection.begin():
                    if not verify_only:
                        imported = load_raw_tables(connection, sources)
                        for section, _, statement in steps:
                            if section == "refresh":
                                run_sql(connection, statement)
                    else:
                        imported = {
                            table: run_sql(connection, f"SELECT COUNT(*) FROM {table}").scalar_one()
                            for table in sources
                        }
                    actual = {table: info.row_count for table, info in sources.items()}
                    if imported != actual:
                        raise RuntimeError("MySQL 原始表行数与九份 CSV 不一致。")
                    results = collect_results(connection, steps)
                    independent = validate_against_csv(connection, sources, profile=profile)
                    counts = {table: run_sql(connection, f"SELECT COUNT(*) FROM {table}").scalar_one()
                              for table in CORE_TABLES}
                    exports = export_tables(connection, folder)
                return {"server": server, "raw_rows": imported, "core_rows": counts,
                        "sql_checks": results, "independent_checks": independent, "exports": exports}
            finally:
                connection.rollback()
                connection.exec_driver_sql("SELECT RELEASE_LOCK(%s)", (lock,))
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="Olist 阶段 1：原始数据、MySQL 数据模型与指标核验")
    parser.add_argument("--project-dir", type=Path, default=CODE_ROOT, help="项目根目录及 .env 所在处")
    parser.add_argument("--data-dir", type=Path, help="原始 CSV 所在处，默认是项目的 data")
    parser.add_argument("--output-dir", type=Path, help="输出位置，默认是项目的 data/processed")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sources-only", action="store_true", help="仅核对 ZIP、解压并剖析九份 CSV")
    mode.add_argument("--verify-only", action="store_true", help="只验证并导出已有的 MySQL 模型")
    args = parser.parse_args()
    project = args.project_dir.resolve()
    output_dir = args.output_dir or project / "data" / "processed"

    try:
        print("核对 ZIP 和九份 CSV…", flush=True)
        sources = prepare_sources(project, args.data_dir)
        profile = profile_sources(sources)
        evidence = {
            "archive": {"name": ARCHIVE_NAME, "sha256": ARCHIVE_SHA256},
            "sources": source_summary(sources),
            "source_profile": profile,
        }
        output_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".phase1-", dir=output_dir) as temp:
            folder = Path(temp)
            filename = "phase1_sources.json" if args.sources_only else "phase1_run.json"
            if not args.sources_only:
                print("运行 MySQL 建模和独立 CSV 对账…", flush=True)
                evidence.update(build(project, sources, profile, folder, args.verify_only))
            with (folder / filename).open("w", encoding="utf-8", newline="\n") as file:
                json.dump(evidence, file, default=str, ensure_ascii=False, indent=2, sort_keys=True)
                file.write("\n")
            for name in evidence.get("exports", {}):
                os.replace(folder / name, output_dir / name)
            os.replace(folder / filename, output_dir / filename)
        print(f"检查完成，证据文件：{output_dir / filename}")
    except SQLAlchemyError as error:
        # SQLAlchemy text may contain raw record values even when parameters are hidden.
        original = getattr(error, "orig", None)
        args = getattr(original, "args", ())
        if args and isinstance(args[0], int) and args[0] in {1044, 1045, 1049, 2003}:
            raise SystemExit(f"MySQL 连接或权限检查失败（{args[0]}）。请核查本地 .env 和项目库权限。")
        if original and args and isinstance(args[0], int):
            raise SystemExit(f"MySQL 执行失败（{args[0]}）：{str(original)}")
        raise SystemExit(f"MySQL 执行失败：{type(error).__name__}")
    except (AssertionError, OSError, ValueError, RuntimeError) as error:
        raise SystemExit(str(error))


if __name__ == "__main__":
    main()
