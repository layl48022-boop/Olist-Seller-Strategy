"""Create and verify the project-scoped MySQL connection."""

import os
import re
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import URL, create_engine
from sqlalchemy.engine import Connection, Engine


PROJECT_DATABASE = re.compile(r"olist_strategy(?:_test(?:_[a-z0-9]+)*)?\Z")


def mysql_engine(project_dir: Path) -> Engine:
    """Prefer explicit environment values over the project's local .env file."""

    config = dotenv_values(project_dir / ".env", interpolate=False, encoding="utf-8-sig")
    defaults = {
        "MYSQL_HOST": "127.0.0.1",
        "MYSQL_PORT": "3306",
        "MYSQL_DATABASE": "olist_strategy",
        "MYSQL_USER": "",
        "MYSQL_PASSWORD": "",
    }
    settings = {}
    for key, default in defaults.items():
        file_value = config.get(key)
        settings[key] = os.environ.get(key, file_value if file_value is not None else default)
    database = settings["MYSQL_DATABASE"]
    if not PROJECT_DATABASE.fullmatch(database) or len(database) > 64:
        raise ValueError("MYSQL_DATABASE 必须是 olist_strategy 或项目的 olist_strategy_test 测试库。")
    if not settings["MYSQL_USER"] or not settings["MYSQL_PASSWORD"]:
        raise ValueError("请在本地 .env 或环境变量中配置 MYSQL_USER 和 MYSQL_PASSWORD。")
    if not settings["MYSQL_HOST"]:
        raise ValueError("MYSQL_HOST 不能为空。")
    try:
        port = int(settings["MYSQL_PORT"])
    except ValueError as exc:
        raise ValueError("MYSQL_PORT 必须为 1–65535 的整数。") from exc
    if not 1 <= port <= 65535:
        raise ValueError("MYSQL_PORT 必须为 1–65535 的整数。")

    url = URL.create(
        "mysql+pymysql",
        username=settings["MYSQL_USER"],
        password=settings["MYSQL_PASSWORD"],
        host=settings["MYSQL_HOST"],
        port=port,
        database=database,
        query={"charset": "utf8mb4"},
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 10},
    )


def check_mysql(connection: Connection) -> dict[str, str]:
    """Check that the selected project database can enforce typed imports."""

    version, database, charset, client_charset, sql_mode = connection.exec_driver_sql(
        "SELECT VERSION(), DATABASE(), @@character_set_database, "
        "@@character_set_connection, @@session.sql_mode"
    ).one()
    major = re.match(r"^(\d+)\.", version)
    if "mariadb" in version.lower() or major is None or int(major.group(1)) < 8:
        raise RuntimeError(f"需要 MySQL 8.0 或以上版本。实际版本为 {version}。")
    if not database or not PROJECT_DATABASE.fullmatch(database):
        raise RuntimeError("当前连接未选择本项目数据库。")
    if charset != "utf8mb4" or client_charset != "utf8mb4":
        raise RuntimeError("项目数据库与连接字符集都必须是 utf8mb4。")
    if not {"STRICT_TRANS_TABLES", "STRICT_ALL_TABLES"}.intersection(sql_mode.split(",")):
        raise RuntimeError("请启用 MySQL 严格 SQL 模式，避免导入值被静默截断。")
    return {"version": version, "database": database, "charset": charset, "sql_mode": sql_mode}
