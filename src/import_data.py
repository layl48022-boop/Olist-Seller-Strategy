"""Verify the Olist archive, retain CSV bytes and import typed raw tables."""

from __future__ import annotations

import csv
import hashlib
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING
from zipfile import ZipFile

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection


ARCHIVE_NAME = "archive (1).zip"
ARCHIVE_SHA256 = "967e41e04fc306fe604e2a693f488995a8b41e5047418f8a5c8e4abd6deca784"
BATCH_SIZE = 5_000

RAW_COLUMNS = {
    "raw_orders": (
        "order_id",
        "customer_id",
        "order_status",
        "order_purchase_timestamp",
        "order_approved_at",
        "order_delivered_carrier_date",
        "order_delivered_customer_date",
        "order_estimated_delivery_date",
    ),
    "raw_order_items": (
        "order_id",
        "order_item_id",
        "product_id",
        "seller_id",
        "shipping_limit_date",
        "price",
        "freight_value",
    ),
    "raw_sellers": (
        "seller_id",
        "seller_zip_code_prefix",
        "seller_city",
        "seller_state",
    ),
    "raw_products": (
        "product_id",
        "product_category_name",
        "product_name_lenght",
        "product_description_lenght",
        "product_photos_qty",
        "product_weight_g",
        "product_length_cm",
        "product_height_cm",
        "product_width_cm",
    ),
    "raw_order_reviews": (
        "review_id",
        "order_id",
        "review_score",
        "review_comment_title",
        "review_comment_message",
        "review_creation_date",
        "review_answer_timestamp",
    ),
    "raw_customers": (
        "customer_id",
        "customer_unique_id",
        "customer_zip_code_prefix",
        "customer_city",
        "customer_state",
    ),
    "raw_category_translation": (
        "product_category_name",
        "product_category_name_english",
    ),
    "raw_order_payments": (
        "order_id",
        "payment_sequential",
        "payment_type",
        "payment_installments",
        "payment_value",
    ),
    "raw_geolocation": (
        "geolocation_zip_code_prefix",
        "geolocation_lat",
        "geolocation_lng",
        "geolocation_city",
        "geolocation_state",
    ),
}
DATE_COLUMNS = {
    "order_purchase_timestamp",
    "order_approved_at",
    "order_delivered_carrier_date",
    "order_delivered_customer_date",
    "order_estimated_delivery_date",
    "shipping_limit_date",
    "review_creation_date",
    "review_answer_timestamp",
}
MONEY_COLUMNS = {
    "price",
    "freight_value",
    "payment_value",
}
COORDINATE_COLUMNS = {
    "geolocation_lat",
    "geolocation_lng",
}
INTEGER_COLUMNS = {
    "order_item_id",
    "product_name_lenght",
    "product_description_lenght",
    "product_photos_qty",
    "product_weight_g",
    "product_length_cm",
    "product_height_cm",
    "product_width_cm",
    "review_score",
    "payment_sequential",
    "payment_installments",
}


@dataclass(frozen=True)
class SourceInfo:
    path: Path
    sha256: str
    row_count: int


def _csv_name(table: str) -> str:
    if table == "raw_category_translation":
        return "product_category_name_translation.csv"
    return f"olist_{table.removeprefix('raw_')}_dataset.csv"


def _digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _extract_member(archive: ZipFile, target: Path) -> None:
    """Publish a fully extracted member without replacing an existing file."""

    temp = NamedTemporaryFile(
        mode="wb", dir=target.parent, prefix=f".{target.name}.", suffix=".part", delete=False
    )
    pending = Path(temp.name)
    try:
        with temp, archive.open(target.name) as member:
            shutil.copyfileobj(member, temp)
        if os.name == "nt":
            pending.rename(target)
        else:
            os.link(pending, target)
    finally:
        pending.unlink(missing_ok=True)


def _csv_records(path: Path, columns: tuple[str, ...]):
    with path.open(encoding="utf-8-sig", newline="") as csv_file:
        records = csv.reader(csv_file, strict=True)
        header = next(records, None)
        if tuple(header or ()) != columns:
            raise ValueError(f"{path.name} 表头与阶段 1 输入契约不一致。")
        for source_row, row in enumerate(records, start=1):
            if len(row) != len(columns):
                raise ValueError(f"{path.name} 逻辑记录 {source_row} 的列数异常。")
            yield source_row, row


def prepare_sources(project_dir: Path, data_dir: Path | None = None) -> dict[str, SourceInfo]:
    """Check pinned ZIP, CRC, member SHA-256 and exact CSV headers and counts."""

    archive_path = project_dir / ARCHIVE_NAME
    data_dir = project_dir / "data" if data_dir is None else data_dir
    if _digest(archive_path) != ARCHIVE_SHA256:
        raise ValueError(f"{ARCHIVE_NAME} 与阶段 0 已核对的 SHA-256 不一致。")
    expected_names = {_csv_name(table) for table in RAW_COLUMNS}
    sources = {}
    with ZipFile(archive_path) as archive:
        actual_names = archive.namelist()
        if len(actual_names) != len(expected_names) or set(actual_names) != expected_names:
            raise ValueError(f"{ARCHIVE_NAME} 中的文件名或数量与九张原始表不一致。")
        data_dir.mkdir(parents=True, exist_ok=True)
        expected_digests = {}
        for member_name in actual_names:
            with archive.open(member_name) as member:
                # Reading each ZIP member to EOF also verifies its CRC.
                expected_digests[member_name] = hashlib.file_digest(member, "sha256").hexdigest()
            target = data_dir / member_name
            if target.exists() and _digest(target) != expected_digests[member_name]:
                raise ValueError(f"{target.name} 与 ZIP 内容不同，请单独核查该文件。")
        for table, columns in RAW_COLUMNS.items():
            target = data_dir / _csv_name(table)
            if not target.exists():
                _extract_member(archive, target)
            fingerprint = _digest(target)
            if fingerprint != expected_digests[target.name]:
                raise ValueError(f"{target.name} SHA-256 校验失败。")
            row_count = sum(1 for _ in _csv_records(target, columns))
            sources[table] = SourceInfo(target, fingerprint, row_count)
    return sources


def source_summary(sources: dict[str, SourceInfo]) -> dict[str, dict]:
    return {
        table: {"file": source.path.name, "sha256": source.sha256, "row_count": source.row_count}
        for table, source in sources.items()
    }


def _decimal_with_scale(value: str, scale: int) -> Decimal:
    parsed = Decimal(value)
    if not parsed.is_finite() or parsed.as_tuple().exponent < -scale:
        raise ValueError("数值不符合原始字段的小数精度。")
    return parsed


def _type_value(column: str, value: str):
    if value == "":
        return None
    if column in DATE_COLUMNS:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is not None:
            raise ValueError("原始时间应为无时区的 DATETIME。")
        return timestamp
    if column in INTEGER_COLUMNS:
        return int(value)
    if column in MONEY_COLUMNS:
        return _decimal_with_scale(value, 2)
    if column in COORDINATE_COLUMNS:
        return _decimal_with_scale(value, 20)
    return value


def load_raw_tables(connection: Connection, sources: dict[str, SourceInfo]) -> dict[str, int]:
    """Reload the typed tables atomically inside the supplied build transaction."""

    if not connection.in_transaction():
        raise RuntimeError("原始数据导入需要阶段 1 的事务连接。")
    counts = {}
    for table, columns in RAW_COLUMNS.items():
        source = sources[table]
        field_list = ", ".join(f"`{k}`" for k in ("source_row", *columns))
        params = ", ".join(["%s"] * (len(columns) + 1))
        insert = f"INSERT INTO `{table}` ({field_list}) VALUES ({params})"
        connection.exec_driver_sql(f"DELETE FROM `{table}`")
        batch = []
        for source_row, row in _csv_records(source.path, columns):
            try:
                typed = tuple(_type_value(column, value) for column, value in zip(columns, row))
            except (ValueError, ArithmeticError) as exc:
                raise ValueError(f"{source.path.name} 逻辑记录 {source_row} 的字段类型异常。") from exc
            batch.append((source_row, *typed))
            if len(batch) == BATCH_SIZE:
                connection.exec_driver_sql(insert, batch)
                batch = []
        if batch:
            connection.exec_driver_sql(insert, batch)
        count = connection.exec_driver_sql(f"SELECT COUNT(*) FROM `{table}`").scalar_one()
        if count != source.row_count or _digest(source.path) != source.sha256:
            raise RuntimeError(f"{table} 行数或导入文件指纹对账失败。")
        counts[table] = count
    return counts
