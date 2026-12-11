"""Cross-check the MySQL model with independent, streaming CSV calculations."""

import calendar
import csv
import hashlib
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from src.import_data import RAW_COLUMNS, SourceInfo


CANDIDATE_KEYS = {
    "raw_orders": ("order_id",),
    "raw_order_items": ("order_id", "order_item_id"),
    "raw_sellers": ("seller_id",),
    "raw_products": ("product_id",),
    "raw_order_reviews": ("order_id", "review_id"),
    "raw_customers": ("customer_id",),
    "raw_category_translation": ("product_category_name",),
    "raw_order_payments": ("order_id", "payment_sequential"),
    "raw_geolocation": ("geolocation_zip_code_prefix",),
}
REFERENCES = {
    "raw_orders": {"customer_id": "raw_customers"},
    "raw_order_items": {"order_id": "raw_orders", "seller_id": "raw_sellers", "product_id": "raw_products"},
    "raw_order_reviews": {"order_id": "raw_orders"},
    "raw_order_payments": {"order_id": "raw_orders"},
    "raw_products": {"product_category_name": "raw_category_translation"},
}
AMOUNT_COLUMNS = {"price", "freight_value", "payment_value"}
COORDINATE_COLUMNS = {"geolocation_lat", "geolocation_lng"}
DATETIME_COLUMNS = {
    "order_purchase_timestamp", "order_approved_at", "order_delivered_carrier_date",
    "order_delivered_customer_date", "order_estimated_delivery_date", "shipping_limit_date",
    "review_creation_date", "review_answer_timestamp",
}
INTEGER_COLUMNS = {
    "order_item_id", "payment_sequential", "payment_installments", "review_score",
    "product_name_lenght", "product_description_lenght", "product_photos_qty",
    "product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm",
}
LONG_TEXT_COLUMNS = {"review_comment_title", "review_comment_message"}
HISTORICAL_CUTOFFS = (datetime(2018, 1, 1), datetime(2018, 2, 1))
CENT = Decimal("0.01")
SNAPSHOT_SQL = Path(__file__).resolve().parents[1] / "sql" / "06_order_snapshot.sql"
HISTORY_FIELDS = (
    "purchased", "known_completed", "visible_reviews_on_purchases", "visible_reviews_on_completed",
    "representative_changes_on_purchases", "representative_changes_on_completed",
    "score_changes_on_purchases", "score_changes_on_completed",
    "handoff_eligible", "handoff_late",
)


def _fail_unless(condition, message):
    if not condition:
        raise AssertionError(message)


def _ratio(numerator, denominator):
    if numerator is None or not denominator:
        return None
    return Decimal(numerator) / Decimal(denominator)


def _money(value):
    return format(value.quantize(CENT), "f") if value is not None else None


def _date(cell):
    return datetime.fromisoformat(cell) if cell else None


def _iso(value):
    return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()


def _rows(source, table):
    with source.path.open(encoding="utf-8-sig", newline="") as data:
        reader = csv.DictReader(data, strict=True)
        _fail_unless(tuple(reader.fieldnames or ()) == RAW_COLUMNS[table], f"{table}: CSV header")
        for row in reader:
            _fail_unless(None not in row and all(value is not None for value in row.values()),
                         f"{table}: malformed CSV at line {reader.line_num}")
            yield row


def _db_type(column):
    if column in AMOUNT_COLUMNS or column in COORDINATE_COLUMNS:
        return "decimal"
    if column in DATETIME_COLUMNS:
        return "datetime"
    if column in INTEGER_COLUMNS:
        return "int"
    if column.endswith("_id") or column.endswith("_state"):
        return "char"
    if column in LONG_TEXT_COLUMNS:
        return "text"
    return "varchar"


def _inspect_table(table, source):
    """Profile exact CSV fields and stable keys, including duplicate geometry rows."""

    columns = RAW_COLUMNS[table]
    types = {column: _db_type(column) for column in columns}
    key_columns = CANDIDATE_KEYS[table]
    refs = {column: Counter() for column in REFERENCES.get(table, {})}
    nulls = Counter({column: 0 for column in columns})
    minimum = {}
    maximum = {}
    negative = Counter()
    zero = Counter()
    scales = Counter()
    invalid = Counter()
    seen = set()
    first_by_key = {}
    distinct_first_keys = set()
    key_nulls = key_repeats = key_conflicts = repeated_rows = 0
    count = 0
    geo = table == "raw_geolocation"
    with source.path.open("rb") as content:
        _fail_unless(hashlib.file_digest(content, "sha256").hexdigest() == source.sha256,
                     f"{table}: input changed since fingerprint")
    for count, row in enumerate(_rows(source, table), start=1):
        # Encode the single wide repeated-key table compactly using an injective
        # separator checked absent from the source fields.
        values = tuple(row.values())
        if geo:
            _fail_unless(not any("\x00" in value for value in values), "NUL in geolocation text")
            record = "\x00".join(values).encode("utf-8")
        else:
            record = values
        duplicate = record in seen
        repeated_rows += duplicate
        seen.add(record)
        key = tuple(row[column] for column in key_columns)
        if not all(key):
            key_nulls += 1
        elif key in first_by_key:
            key_repeats += 1
            key_conflicts += not duplicate and first_by_key[key] != record
        else:
            first_by_key[key] = record
            distinct_first_keys.add(key[0])
        for column, counter in refs.items():
            if row[column] != "":
                counter[row[column]] += 1
        for column, value in row.items():
            if value == "":
                nulls[column] += 1
                continue
            kind = types[column]
            try:
                if kind == "decimal":
                    parsed = Decimal(value)
                    _fail_unless(parsed.is_finite(), f"{table}.{column}: nonfinite decimal")
                    scales[column] = max(scales[column], 0, -parsed.as_tuple().exponent)
                elif kind == "int":
                    parsed = int(value)
                elif kind == "datetime":
                    parsed = _date(value)
                else:
                    continue
            except (ValueError, ArithmeticError):
                invalid[column] += 1
                continue
            if column not in minimum or parsed < minimum[column]:
                minimum[column] = parsed
            if column not in maximum or parsed > maximum[column]:
                maximum[column] = parsed
            if kind in {"int", "decimal"}:
                negative[column] += parsed < 0
                zero[column] += parsed == 0
    _fail_unless(count == source.row_count, f"{table}: CSV record count changed")
    ranges = {
        column: {"min": _iso(minimum[column]), "max": _iso(maximum[column])}
        for column in minimum if types[column] == "datetime"
    }
    numeric = {
        column: {
            "min": str(minimum[column]), "max": str(maximum[column]),
            "negative_count": negative[column], "zero_count": zero[column],
            "max_scale": scales[column],
        }
        for column in minimum if types[column] in {"int", "decimal"}
    }
    return {
        "file": source.path.name,
        "sha256": source.sha256,
        "rows": count,
        "columns": list(columns),
        "mysql_types": types,
        "null_counts": dict(nulls),
        "null_shares": {column: float(_ratio(value, count)) if count else None
                        for column, value in nulls.items()},
        "key_columns": list(key_columns),
        "key_role": "non_unique_postcode" if geo else "candidate_business_key",
        "key_null_rows": key_nulls,
        "distinct_nonnull_keys": len(first_by_key),
        "repeated_nonnull_key_rows": key_repeats,
        "distinct_conflicting_key_rows": key_conflicts,
        "duplicate_record_rows": repeated_rows,
        "invalid_typed_values": dict(invalid),
        "date_ranges": ranges,
        "numeric": numeric,
    }, distinct_first_keys, refs


def _raw_profile(sources):
    raw_tables = {}
    keys = {}
    references = {}
    for table, source in sources.items():
        raw_tables[table], keys[table], references[table] = _inspect_table(table, source)
    unmatched = {}
    for table, columns in references.items():
        for column, observed in columns.items():
            target = REFERENCES[table][column]
            missing = {key: count for key, count in observed.items() if key not in keys[target]}
            unmatched[f"{table}.{column}"] = {
                "target_table": target,
                "nonnull_ref_rows": sum(observed.values()),
                "unmatched_rows": sum(missing.values()),
                "distinct_unmatched_values": len(missing),
                "unmatched_examples": [
                    {"value": value, "rows": missing[value]} for value in sorted(missing)[:10]
                ],
            }
    return raw_tables, unmatched


def _measurements():
    return {
        "valid_order_count": 0, "item_count": 0, "gmv": Decimal(0),
        "freight_value": Decimal(0), "single_seller_order_count": 0,
        "delivery_duration_eligible_count": 0, "delivery_elapsed_seconds_total": 0,
        "delivery_eligible_count": 0, "delivery_late_count": 0,
        "handoff_eligible_count": 0, "handoff_late_count": 0,
        "handoff_eligible_count_latest": 0, "handoff_late_count_latest": 0,
        "review_eligible_count": 0, "review_score_total": 0, "low_review_count": 0,
    }


def _rollup_quality(accum, seconds, late_delivery, review, handoff_first, handoff_last):
    if seconds is not None:
        accum["delivery_duration_eligible_count"] += 1
        accum["delivery_elapsed_seconds_total"] += seconds
    if late_delivery is not None:
        accum["delivery_eligible_count"] += 1
        accum["delivery_late_count"] += late_delivery
    if review is not None:
        accum["review_eligible_count"] += 1
        accum["review_score_total"] += review
        accum["low_review_count"] += review <= 2
    if handoff_first is not None:
        accum["handoff_eligible_count"] += 1
        accum["handoff_late_count"] += handoff_first
    if handoff_last is not None:
        accum["handoff_eligible_count_latest"] += 1
        accum["handoff_late_count_latest"] += handoff_last


def _final_metrics(accum):
    order_count = accum["valid_order_count"]
    return {
        **accum,
        "gmv": _money(accum["gmv"]),
        "freight_value": _money(accum["freight_value"]),
        "aov": _ratio(accum["gmv"], order_count),
        "average_delivery_days": _ratio(
            accum["delivery_elapsed_seconds_total"], accum["delivery_duration_eligible_count"] * 86400
        ),
        "delivery_late_rate": _ratio(accum["delivery_late_count"], accum["delivery_eligible_count"]),
        "handoff_late_rate": _ratio(accum["handoff_late_count"], accum["handoff_eligible_count"]),
        "handoff_late_rate_latest": _ratio(
            accum["handoff_late_count_latest"], accum["handoff_eligible_count_latest"]
        ),
        "average_review_score": _ratio(accum["review_score_total"], accum["review_eligible_count"]),
        "low_review_rate": _ratio(accum["low_review_count"], accum["review_eligible_count"]),
        "review_coverage": _ratio(accum["review_eligible_count"], accum["single_seller_order_count"]),
    }


def _reviews_from_csv(sources, orders):
    table = "raw_order_reviews"
    review_counts = Counter()
    review_id_counts = Counter()
    invalid = Counter()
    eligible_reviews = defaultdict(list)
    for seq, review in enumerate(_rows(sources[table], table), start=1):
        order_id = review["order_id"]
        review_id = review["review_id"]
        review_counts[order_id] += 1
        review_id_counts[review_id] += 1
        if order_id not in orders:
            invalid["order_unmatched"] += 1
            continue
        purchased = orders[order_id][1]
        creation = _date(review["review_creation_date"])
        answer = _date(review["review_answer_timestamp"])
        score = int(review["review_score"]) if review["review_score"] else None
        bad_score = score is None or not 1 <= score <= 5
        bad_creation = creation is None or creation.date() < purchased.date()
        bad_answer = answer is None or answer < purchased or (creation is not None and answer < creation)
        invalid["score_outside_1_to_5_or_missing"] += bad_score
        invalid["creation_before_purchase_day_or_missing"] += bad_creation
        invalid["answer_before_purchase_or_creation_or_missing"] += bad_answer
        if not (bad_score or bad_creation or bad_answer):
            eligible_reviews[order_id].append((answer, creation, review_id, seq, score))
    candidates = {}
    for order_id, records in eligible_reviews.items():
        records.sort()
        candidates[order_id] = records
    audit = {
        "review_order_count_raw": len(review_counts),
        "orders_with_multiple_source_reviews": sum(n > 1 for n in review_counts.values()),
        "review_ids_repeated_in_source": sum(n > 1 for n in review_id_counts.values()),
        "candidate_review_rows": sum(len(values) for values in candidates.values()),
        "invalid_reasons": dict(invalid),
    }
    return candidates, audit


def _review_comparison(orders, candidates, scope):
    order_ids = [order_id for order_id, order in orders.items()
                 if scope == "all_orders" or order[0] == "delivered"]
    reviewed = [candidates[order_id] for order_id in order_ids if order_id in candidates]
    first_scores = [reviews[0][-1] for reviews in reviewed]
    last_scores = [reviews[-1][-1] for reviews in reviewed]
    applicable = len(order_ids)
    eligible = len(reviewed)
    low_first = sum(score <= 2 for score in first_scores)
    low_last = sum(score <= 2 for score in last_scores)
    return {
        "scope": scope, "applicable_order_count": applicable,
        "eligible_orders_first": eligible, "eligible_orders_last": eligible,
        "average_score_first": _ratio(sum(first_scores), eligible),
        "average_score_last": _ratio(sum(last_scores), eligible),
        "low_orders_first": low_first, "low_orders_last": low_last,
        "orders_with_multiple_eligible_reviews": sum(len(reviews) > 1 for reviews in reviewed),
        "changed_scores": sum(first != last for first, last in zip(first_scores, last_scores)),
        "coverage_first": _ratio(eligible, applicable), "coverage_last": _ratio(eligible, applicable),
        "low_rate_first": _ratio(low_first, eligible), "low_rate_last": _ratio(low_last, eligible),
    }


def _handoff_flags(purchased, carrier, actual, deadlines):
    chronological = [deadline for deadline in deadlines if deadline is not None and deadline >= purchased]
    bounded = [deadline for deadline in chronological if deadline - purchased <= timedelta(days=365)]
    strict_complete = len(bounded) == len(deadlines)
    ordinary_handoff = carrier is not None and carrier >= purchased
    logical_handoff = ordinary_handoff and (actual is None or carrier <= actual)
    return {
        "earliest_complete": (carrier > min(bounded)) if logical_handoff and strict_complete else None,
        "latest_complete": (carrier > max(bounded)) if logical_handoff and strict_complete else None,
        "earliest_allow_partial": (carrier > min(bounded)) if logical_handoff and bounded else None,
        "earliest_no_cap": (carrier > min(chronological))
        if logical_handoff and len(chronological) == len(deadlines) else None,
        "earliest_allow_reversed_handoff": (carrier > min(bounded))
        if ordinary_handoff and strict_complete else None,
    }


def _months(first, last):
    current = first
    while current <= last:
        yield current
        current = date(current.year + (current.month == 12), (current.month % 12) + 1, 1)


def _monthly_profile(order_dates, delivered_dates, monthly, statuses_month):
    all_months = sorted(order_dates)
    delivered_months = sorted(delivered_dates)
    results = []
    prior = None
    for month in _months(all_months[0], all_months[-1]):
        calendar_days = calendar.monthrange(month.year, month.month)[1]
        source_month_days = len(order_dates.get(month, ()))
        delivered_month_days = len(delivered_dates.get(month, ()))
        status = statuses_month.get(month, {})
        all_orders = sum(status.values())
        delivered = status.get("delivered", 0)
        canceled = status.get("canceled", 0)
        unfinished = all_orders - delivered - canceled
        if not all_orders:
            coverage = "no_observation"
        elif not delivered:
            coverage = "no_delivered"
        elif month in (all_months[0], all_months[-1], delivered_months[0], delivered_months[-1]):
            coverage = "boundary"
        elif min(source_month_days, delivered_month_days) < calendar_days:
            coverage = "sparse"
        else:
            coverage = "candidate"
        month_trade = monthly.get(month)
        if delivered:
            gmv = month_trade["gmv"]
            freight = month_trade["freight_value"]
            item_count = month_trade["item_count"]
            sellers = len(month_trade["sellers"])
        elif all_orders:
            gmv, freight, item_count, sellers = Decimal(0), Decimal(0), 0, 0
        else:
            gmv, freight, item_count, sellers = None, None, None, None
        row = {
            "purchase_month": month, "month_coverage_status": coverage,
            "is_trend_candidate": int(coverage == "candidate"), "all_order_count": all_orders,
            "calendar_days": calendar_days, "observed_order_days": source_month_days,
            "delivered_order_days": delivered_month_days,
            "valid_order_count": delivered if all_orders else None,
            "gmv": gmv, "item_count": item_count, "freight_value": freight, "active_seller_count": sellers,
            "aov": _ratio(gmv, delivered), "avg_item_price": _ratio(gmv, item_count),
            "avg_seller_gmv": _ratio(gmv, sellers),
            "canceled_order_count": canceled if all_orders else None,
            "cancellation_rate": _ratio(canceled, all_orders),
            "unfinished_order_count": unfinished if all_orders else None,
            "unfinished_order_rate": _ratio(unfinished, all_orders),
            "nondelivered_order_count": canceled + unfinished if all_orders else None,
            "nondelivered_order_rate": _ratio(canceled + unfinished, all_orders),
            "status_counts": dict(status),
        }
        for field, metric in (("gmv", "gmv_mom"), ("valid_order_count", "order_count_mom"),
                              ("active_seller_count", "active_seller_mom")):
            row[metric] = None
            if prior and row["is_trend_candidate"] and prior["is_trend_candidate"] and row[field] is not None and prior[field]:
                row[metric] = _ratio(row[field] - prior[field], prior[field])
        results.append(row)
        prior = row
    return results


def _business_profile(sources):
    orders = {}
    order_dates = defaultdict(set)
    delivered_dates = defaultdict(set)
    statuses_month = defaultdict(Counter)
    statuses = Counter()
    dates_audit = Counter()
    eligible_reviews = {}
    order_quality = defaultdict(_measurements)
    seller_month = defaultdict(_measurements)
    monthly = defaultdict(lambda: {"gmv": Decimal(0), "freight_value": Decimal(0),
                                   "item_count": 0, "sellers": set()})
    table = "raw_orders"
    for row in _rows(sources[table], table):
        purchased = _date(row["order_purchase_timestamp"])
        status = row["order_status"]
        approved = _date(row["order_approved_at"])
        carrier = _date(row["order_delivered_carrier_date"])
        actual = _date(row["order_delivered_customer_date"])
        expected = _date(row["order_estimated_delivery_date"])
        order_id = row["order_id"]
        _fail_unless(bool(order_id) and order_id not in orders and purchased is not None,
                     "Raw canonical orders require distinct IDs and purchase dates.")
        orders[order_id] = (status, purchased, approved, carrier, actual, expected)
        month = purchased.date().replace(day=1)
        order_dates[month].add(purchased.date())
        statuses[status] += 1
        statuses_month[month][status] += 1
        if status == "delivered":
            delivered_dates[month].add(purchased.date())
            dates_audit["delivered_missing_approval"] += approved is None
            dates_audit["delivered_missing_handoff"] += carrier is None
            dates_audit["delivered_missing_actual"] += actual is None
        dates_audit["approved_before_purchase"] += approved is not None and approved < purchased
        dates_audit["carrier_before_purchase"] += carrier is not None and carrier < purchased
        dates_audit["delivery_before_purchase"] += actual is not None and actual < purchased
        dates_audit["estimated_day_before_purchase"] += (
            expected is not None and expected.date() < purchased.date()
        )
        dates_audit["carrier_before_approval"] += (
            carrier is not None and approved is not None and carrier < approved
        )
        dates_audit["delivery_before_carrier"] += carrier is not None and actual is not None and actual < carrier
    eligible_reviews, review_audit = _reviews_from_csv(sources, orders)
    items_by_order = defaultdict(lambda: defaultdict(list))
    deadlines_audit = Counter()
    all_amounts = {"price": Decimal(0), "freight_value": Decimal(0), "payment_value": Decimal(0)}
    table = "raw_order_items"
    for item in _rows(sources[table], table):
        order_id = item["order_id"]
        price = Decimal(item["price"]) if item["price"] else None
        freight = Decimal(item["freight_value"]) if item["freight_value"] else None
        deadline = _date(item["shipping_limit_date"])
        purchased = orders[order_id][1]
        if price is not None:
            all_amounts["price"] += price
        if freight is not None:
            all_amounts["freight_value"] += freight
        deadlines_audit["missing"] += deadline is None
        deadlines_audit["before_purchase"] += deadline is not None and deadline < purchased
        deadlines_audit["over_365_days_after_purchase"] += (
            deadline is not None and deadline - purchased > timedelta(days=365)
        )
        items_by_order[order_id][item["seller_id"]].append((price, freight, deadline))
    table = "raw_order_payments"
    payment_counts = Counter()
    for row in _rows(sources[table], table):
        payment_counts[row["order_id"]] += 1
        if row["payment_value"]:
            all_amounts["payment_value"] += Decimal(row["payment_value"])

    no_items_status = Counter()
    grains = Counter()
    historical = {cutoff: Counter(dict.fromkeys(HISTORY_FIELDS, 0)) for cutoff in HISTORICAL_CUTOFFS}
    durations = []
    review_changed_example = None
    handoff_sensitivity = defaultdict(Counter)
    delivery_boundaries = Counter()
    for order_id, (status, purchased, _, carrier, actual, expected) in orders.items():
        grouped = items_by_order.get(order_id, {})
        is_delivered = status == "delivered"
        month = purchased.date().replace(day=1)
        single = len(grouped) == 1 and "" not in grouped
        item_count = sum(len(group) for group in grouped.values())
        row_reviews = eligible_reviews.get(order_id, [])
        score = row_reviews[-1][-1] if row_reviews else None
        if len(row_reviews) > 1 and row_reviews[0][-1] != score and review_changed_example is None:
            review_changed_example = {
                "order_id": order_id, "first_score": row_reviews[0][-1], "last_score": score,
                "first_available_at": row_reviews[0][0], "last_available_at": row_reviews[-1][0],
            }
        for cutoff, counts in historical.items():
            if purchased >= cutoff:
                continue
            known_completed = is_delivered and actual is not None and purchased <= actual < cutoff
            visible = next((review for review in reversed(row_reviews) if review[0] < cutoff), None)
            changed = visible is not None and visible != row_reviews[-1]
            score_changed = changed and visible[-1] != row_reviews[-1][-1]
            counts["purchased"] += 1
            counts["known_completed"] += known_completed
            counts["visible_reviews_on_purchases"] += visible is not None
            counts["visible_reviews_on_completed"] += known_completed and visible is not None
            counts["representative_changes_on_purchases"] += changed
            counts["representative_changes_on_completed"] += known_completed and changed
            counts["score_changes_on_purchases"] += score_changed
            counts["score_changes_on_completed"] += known_completed and score_changed
            if single and carrier is not None and carrier < cutoff:
                visible_actual = actual if actual is not None and actual < cutoff else None
                deadlines = [item[2] for item in next(iter(grouped.values()))]
                late_handoff = _handoff_flags(purchased, carrier, visible_actual, deadlines)["earliest_complete"]
                counts["handoff_eligible"] += late_handoff is not None
                counts["handoff_late"] += late_handoff is True
        if not item_count:
            no_items_status[status] += 1
        grains["platform_orders"] += 1
        grains["with_item_orders"] += item_count > 0
        grains["multi_item_orders"] += item_count > 1
        grains["multi_seller_orders"] += len(grouped) > 1
        grains["seller_order_rows"] += len(grouped)
        if not is_delivered:
            continue
        grains["delivered_orders"] += 1
        grains["delivered_multi_item_orders"] += item_count > 1
        grains["delivered_multi_seller_orders"] += len(grouped) > 1
        grains["delivered_single_seller_orders"] += single
        grains["delivered_seller_order_rows"] += len(grouped)
        observed_delivery = actual is not None and actual >= purchased
        elapsed_seconds = int((actual - purchased).total_seconds()) if observed_delivery else None
        if elapsed_seconds is not None:
            durations.append(elapsed_seconds)
        late = None
        if observed_delivery and expected is not None and expected.date() >= purchased.date():
            delta = (actual.date() - expected.date()).days
            late = int(delta > 0)
            delivery_boundaries["same_expected_day_orders"] += delta == 0
            delivery_boundaries["next_expected_day_orders"] += delta == 1
        order_quality[month]["valid_order_count"] += 1
        order_quality[month]["single_seller_order_count"] += single
        handoff = _handoff_flags(purchased, carrier, actual, [item[2] for item in next(iter(grouped.values()))]) if single else {}
        _rollup_quality(
            order_quality[month], elapsed_seconds, late, score,
            handoff.get("earliest_complete"), handoff.get("latest_complete"),
        )
        for rule, is_late in handoff.items():
            calc = handoff_sensitivity[rule]
            calc["applicable_order_count"] += 1
            calc["eligible_order_count"] += is_late is not None
            calc["late_order_count"] += is_late is True
        for seller, items in grouped.items():
            prices = [item[0] for item in items if item[0] is not None and item[0] >= 0]
            freights = [item[1] for item in items if item[1] is not None and item[1] >= 0]
            gmv = sum(prices, Decimal(0))
            freight = sum(freights, Decimal(0))
            trade = monthly[month]
            trade["gmv"] += gmv
            trade["freight_value"] += freight
            trade["item_count"] += len(prices)
            trade["sellers"].add(seller)
            agg = seller_month[(seller, month)]
            agg["valid_order_count"] += 1
            agg["item_count"] += len(prices)
            agg["gmv"] += gmv
            agg["freight_value"] += freight
            if single:
                agg["single_seller_order_count"] += 1
                _rollup_quality(agg, elapsed_seconds, late, score,
                                handoff["earliest_complete"], handoff["latest_complete"])
    grains["seller_month_rows"] = len(seller_month)
    platform_month = _monthly_profile(order_dates, delivered_dates, monthly, statuses_month)
    seller_samples = sorted({
        min(seller_month),
        max(seller_month, key=lambda key: (seller_month[key]["gmv"], key)),
        max(seller_month, key=lambda key: (seller_month[key]["handoff_late_count"], key)),
        max(seller_month, key=lambda key: (seller_month[key]["low_review_count"], key)),
        min(key for key, item in seller_month.items() if item["single_seller_order_count"] == 0),
    })
    monthly_quality = []
    for month, quality in sorted(order_quality.items()):
        row = _final_metrics(quality)
        row["purchase_month"] = month
        row["delivered_order_count"] = row.pop("valid_order_count")
        row["review_coverage"] = _ratio(row["review_eligible_count"], row["delivered_order_count"])
        monthly_quality.append(row)
    durations.sort()
    size = len(durations)
    middle_seconds = durations[(size - 1) // 2] + durations[size // 2] if size else None
    return {
        "delivery_duration": {
            "delivery_duration_eligible_count": size,
            "average_delivery_days": _ratio(sum(durations), size * 86400),
            "p50_delivery_days": _ratio(middle_seconds, 2 * 86400),
        },
        "status_counts": dict(statuses),
        "status_shares": {status: _ratio(count, len(orders)) for status, count in statuses.items()},
        "all_source_amounts": {column: _money(value) for column, value in all_amounts.items()},
        "order_grain": dict(grains),
        "no_item_status_counts": dict(no_items_status),
        "order_date_flags": dict(dates_audit),
        "item_deadline_flags": dict(deadlines_audit),
        "delivery_day_boundaries": dict(delivery_boundaries),
        "as_of": {_iso(cutoff): dict(counts) for cutoff, counts in historical.items()},
        "review_audit": review_audit,
        "review_changed_example": review_changed_example,
        "review_sensitivity": [_review_comparison(orders, eligible_reviews, scope)
                               for scope in ("all_orders", "delivered")],
        "handoff_sensitivity": [
            {"rule_name": rule, **counts,
             "late_rate": _ratio(counts["late_order_count"], counts["eligible_order_count"]),
             "eligible_coverage": _ratio(counts["eligible_order_count"], counts["applicable_order_count"])}
            for rule, counts in sorted(handoff_sensitivity.items())
        ],
        "payment_orders": len(payment_counts),
        "payment_orders_with_multiple_rows": sum(count > 1 for count in payment_counts.values()),
        "platform_month": platform_month,
        "platform_month_quality": monthly_quality,
        "seller_month_samples": [
            {"seller_id": seller, "purchase_month": month, **_final_metrics(seller_month[(seller, month)])}
            for seller, month in seller_samples
        ],
        "totals": {
            "gmv": _money(sum(row["gmv"] for row in monthly.values())),
            "freight_value": _money(sum(row["freight_value"] for row in monthly.values())),
            "item_count": sum(row["item_count"] for row in monthly.values()),
            "active_seller_count": len(set().union(*(row["sellers"] for row in monthly.values()))),
            "valid_order_count": grains["delivered_orders"],
            "seller_valid_order_count": grains["delivered_seller_order_rows"],
            "all_order_count": len(orders),
            "aov": _ratio(sum(row["gmv"] for row in monthly.values()), grains["delivered_orders"]),
            "cancellation_rate": _ratio(statuses["canceled"], len(orders)),
            "unfinished_order_rate": _ratio(len(orders) - statuses["canceled"] - statuses["delivered"], len(orders)),
        },
    }


def _serializable(value):
    if isinstance(value, (date, datetime)):
        return _iso(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: _serializable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serializable(item) for item in value]
    return value


def profile_sources(sources: dict[str, SourceInfo]) -> dict:
    """Return an independent, JSON-ready raw profile and candidate metric baseline."""

    raw_tables, unmatched = _raw_profile(sources)
    return _serializable({
        "raw_tables": raw_tables, "foreign_key_checks": unmatched,
        **_business_profile(sources),
    })


CORE_KEYS = {
    "fact_orders": ("order_id",),
    "fact_order_items": ("order_id", "order_item_id"),
    "seller_order": ("seller_id", "order_id"),
    "seller_month": ("seller_id", "purchase_month"),
}
QUALITY_COLUMNS = (
    "delivered_order_count", "single_seller_order_count", "delivery_duration_eligible_count",
    "average_delivery_days", "delivery_eligible_count", "delivery_late_count", "review_eligible_count",
    "average_review_score", "low_review_count", "delivery_late_rate", "low_review_rate", "review_coverage",
    "handoff_eligible_count", "handoff_late_count", "handoff_late_rate",
)
RATIO_COLUMNS = {
    "aov", "avg_item_price", "avg_seller_gmv", "average_delivery_days", "delivery_late_rate",
    "handoff_late_rate", "handoff_late_rate_latest", "average_review_score", "low_review_rate",
    "review_coverage", "cancellation_rate", "unfinished_order_rate", "nondelivered_order_rate",
    "gmv_mom", "order_count_mom", "active_seller_mom", "average_score_first", "average_score_last",
    "coverage_first", "coverage_last", "low_rate_first", "low_rate_last", "late_rate", "eligible_coverage",
    "p50_delivery_days",
}
AMOUNT_AVERAGES = {"aov", "avg_item_price", "avg_seller_gmv"}
MONEY_FIELDS = {"gmv", "freight_value", "price", "payment_amount"}


def _query(connection, sql, params=()):
    return [dict(row) for row in connection.exec_driver_sql(sql, params).mappings()]


def _scalar(connection, sql, params=()):
    return connection.exec_driver_sql(sql, params).scalar_one()


def _compare_fields(actual, expected, context):
    for field, value in expected.items():
        actual_value = actual[field]
        if value is None or actual_value is None:
            matches = actual_value is None and value is None
        elif field in RATIO_COLUMNS:
            places = 6 if field in AMOUNT_AVERAGES else 8
            rounded = Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
            matches = isinstance(actual_value, Decimal) and actual_value.as_tuple().exponent == -places and actual_value == rounded
        elif field in MONEY_FIELDS:
            matches = Decimal(actual_value) == Decimal(value)
        elif isinstance(actual_value, (date, datetime)):
            matches = _iso(actual_value) == value
        else:
            matches = actual_value == value
        _fail_unless(matches, f"{context}.{field}: MySQL={actual_value!r}, CSV={value!r}")


def _validate_raw(connection, sources, profile):
    metadata = _query(connection, """
        SELECT TABLE_NAME AS table_name, COLUMN_NAME AS column_name, DATA_TYPE AS data_type,
               CHARACTER_SET_NAME AS charset, NUMERIC_SCALE AS scale
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND LEFT(TABLE_NAME, 3) = 'raw'
        ORDER BY TABLE_NAME, ORDINAL_POSITION
    """)
    by_table = defaultdict(list)
    for field in metadata:
        by_table[field["table_name"]].append(field)
    primary_keys = defaultdict(list)
    for row in _query(connection, """
        SELECT TABLE_NAME AS table_name, COLUMN_NAME AS column_name
        FROM INFORMATION_SCHEMA.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE() AND INDEX_NAME = 'PRIMARY'
        ORDER BY TABLE_NAME, SEQ_IN_INDEX
    """):
        primary_keys[row["table_name"]].append(row["column_name"])
    imported = {}
    for table, expected in profile["raw_tables"].items():
        fields = by_table[table]
        names = [field["column_name"] for field in fields]
        _fail_unless(names == ["source_row", *expected["columns"]], f"{table}: MySQL column order")
        _fail_unless(fields[0]["data_type"] == "bigint", f"{table}: source_row type")
        _fail_unless(primary_keys[table] == ["source_row"], f"{table}: source_row PK")
        for field in fields[1:]:
            column = field["column_name"]
            expected_type = expected["mysql_types"][column]
            _fail_unless(field["data_type"] == expected_type, f"{table}.{column}: MySQL type")
            if expected_type in {"char", "varchar", "text"}:
                encoding = "ascii" if column.endswith("_id") or column.endswith("_zip_code_prefix") else "utf8mb4"
                _fail_unless(field["charset"] == encoding, f"{table}.{column}: character set")
            if column in AMOUNT_COLUMNS | COORDINATE_COLUMNS:
                scale = 2 if column in AMOUNT_COLUMNS else 20
                _fail_unless(field["scale"] == scale, f"{table}.{column}: decimal precision")
        count, first, last = connection.exec_driver_sql(
            f"SELECT COUNT(*), MIN(source_row), MAX(source_row) FROM {table}"
        ).one()
        _fail_unless(count == expected["rows"] and first == 1 and last == count, f"{table}: imported row span")
        imported[table] = count
        key_columns = ", ".join(expected["key_columns"])
        distinct = _scalar(connection, f"SELECT COUNT(DISTINCT {key_columns}) FROM {table}")
        _fail_unless(distinct == expected["distinct_nonnull_keys"], f"{table}: candidate-key distinct count")
        nulls = _query(connection, "SELECT " + ", ".join(
            f"SUM({column} IS NULL) AS {column}" for column in expected["columns"]
        ) + f" FROM {table}")[0]
        _compare_fields(nulls, expected["null_counts"], f"{table}: missing-count reconciliation")
    for name, check in profile["foreign_key_checks"].items():
        table, column = name.split(".")
        target = check["target_table"]
        unmatched = _scalar(connection, f"""
            SELECT COUNT(*) FROM {table} AS origin
            LEFT JOIN {target} AS ref ON ref.{column} = origin.{column}
            WHERE origin.{column} IS NOT NULL AND ref.{column} IS NULL
        """)
        _fail_unless(unmatched == check["unmatched_rows"], f"{name}: unmatched foreign references")
    text = "São João — “评价” 🚚"
    _fail_unless(_scalar(connection, "SELECT %s", (text,)) == text, "utf8mb4 client round trip")
    review_table = "raw_order_reviews"
    for seq, row in enumerate(_rows(sources[review_table], review_table), start=1):
        comment = row["review_comment_message"]
        if any(ord(character) > 127 for character in comment) and ("\n" in comment or '"' in comment):
            saved = _scalar(connection, "SELECT review_comment_message FROM raw_order_reviews WHERE source_row = %s",
                            (seq,))
            _fail_unless(saved == comment, "Raw accented review with a quote or line break")
            break
    else:
        raise AssertionError("Expected a real quoted/multiline review for encoding reconciliation.")
    return imported, primary_keys


def _validate_grains(connection, profile, primary_keys):
    expected = {
        "fact_orders": profile["raw_tables"]["raw_orders"]["rows"],
        "fact_order_items": profile["raw_tables"]["raw_order_items"]["rows"],
        "seller_order": profile["order_grain"]["seller_order_rows"],
        "seller_month": profile["order_grain"]["seller_month_rows"],
    }
    for table, key in CORE_KEYS.items():
        _fail_unless(tuple(primary_keys[table]) == key, f"{table}: primary key")
        count, unique = connection.exec_driver_sql(
            f"SELECT COUNT(*), COUNT(DISTINCT {', '.join(key)}) FROM {table}"
        ).one()
        _fail_unless(count == unique == expected[table], f"{table}: grain and expected record count")
    no_items = {
        row["order_status"]: row["order_count"]
        for row in _query(connection, """
            SELECT order_status, COUNT(*) AS order_count FROM fact_orders
            WHERE item_count = 0 GROUP BY order_status
        """)
    }
    _fail_unless(no_items == profile["no_item_status_counts"], "No-item orders preserved by status")
    sizes = _query(connection, """
        SELECT
            COUNT(*) AS platform_orders,
            SUM(item_count > 0) AS with_item_orders,
            SUM(item_count > 1) AS multi_item_orders,
            SUM(seller_count > 1) AS multi_seller_orders,
            SUM(order_status = 'delivered') AS delivered_orders,
            SUM(order_status = 'delivered' AND item_count > 1) AS delivered_multi_item_orders,
            SUM(order_status = 'delivered' AND seller_count > 1) AS delivered_multi_seller_orders,
            SUM(order_status = 'delivered' AND is_single_seller = 1) AS delivered_single_seller_orders
        FROM fact_orders
    """)[0]
    _compare_fields(sizes, {key: profile["order_grain"][key] for key in sizes}, "Order/item/seller grain")
    amounts = _query(connection, "SELECT SUM(price) AS price, SUM(freight_value) AS freight_value FROM fact_order_items")[0]
    all_amounts = profile["all_source_amounts"]
    _compare_fields(amounts, {key: all_amounts[key] for key in amounts}, "Join amount and freight without fan-out")
    payments = _query(connection, """
        SELECT SUM(payment_amount) AS payment_amount, SUM(payment_record_count) AS payment_count,
               SUM(payment_record_count > 0) AS paid_orders
        FROM fact_orders
    """)[0]
    _compare_fields(payments, {
        "payment_amount": all_amounts["payment_value"],
        "payment_count": profile["raw_tables"]["raw_order_payments"]["rows"],
        "paid_orders": profile["payment_orders"],
    }, "Order-level aggregate payment without fan-out")
    return expected


def _snapshot(connection, cutoff):
    connection.exec_driver_sql("SET @feature_cutoff = %s", (cutoff,))
    sql = SNAPSHOT_SQL.read_text(encoding="utf-8").strip().removesuffix(";")
    return [dict(row) for row in connection.exec_driver_sql(
        sql, execution_options={"no_parameters": True}
    ).mappings()]


def _validate_windows(connection, profile):
    full_reviews = {
        row["order_id"]: (row["source_row"], row["review_score"])
        for row in _query(connection, "SELECT order_id, last_review_source_row AS source_row, review_score FROM review_order")
    }
    snapshots = {}
    for cutoff_text, expected in profile["as_of"].items():
        cutoff = datetime.fromisoformat(cutoff_text)
        rows = _snapshot(connection, cutoff)
        counts = Counter(dict.fromkeys(HISTORY_FIELDS, 0))
        _fail_unless(len({row["order_id"] for row in rows}) == len(rows), "One snapshot row per order")
        for row in rows:
            for field in ("purchased_at", "completed_at", "visible_handoff_at", "review_available_at"):
                value = row[field]
                _fail_unless(value is None or value < cutoff, f"Future/same-second event at {cutoff}: {field}")
            completed = bool(row["completed_before_cutoff"])
            _fail_unless(completed == (row["completed_at"] is not None), "Signature-backed completion")
            review = row["review_source_row"]
            full = full_reviews.get(row["order_id"])
            changed = review is not None and review != full[0]
            score_changed = changed and row["review_score"] != full[1]
            counts["purchased"] += 1
            counts["known_completed"] += completed
            counts["visible_reviews_on_purchases"] += review is not None
            counts["visible_reviews_on_completed"] += completed and review is not None
            counts["representative_changes_on_purchases"] += changed
            counts["representative_changes_on_completed"] += completed and changed
            counts["score_changes_on_purchases"] += score_changed
            counts["score_changes_on_completed"] += completed and score_changed
            counts["handoff_eligible"] += row["handoff_late_earliest"] is not None
            counts["handoff_late"] += row["handoff_late_earliest"] == 1
        _compare_fields(counts, expected, f"Snapshot per-CSV reconciliation {cutoff_text}")
        snapshots[cutoff_text] = dict(counts)
    boundaries = _query(connection, """
        SELECT SUM(DATEDIFF(order_delivered_customer_date, order_estimated_delivery_date) = 0
                   AND delivered_late = 0) AS same_expected_day_orders,
               SUM(DATEDIFF(order_delivered_customer_date, order_estimated_delivery_date) = 1
                   AND delivered_late = 1) AS next_expected_day_orders
        FROM fact_orders WHERE delivered_late IS NOT NULL
    """)[0]
    _compare_fields(boundaries, profile["delivery_day_boundaries"], "Delivery calendar-day boundary")
    return snapshots


def _validate_metrics(connection, profile):
    platform_month = _query(connection, "SELECT * FROM platform_month ORDER BY purchase_month")
    expected_months = profile["platform_month"]
    _fail_unless(len(platform_month) == len(expected_months), "Complete calendar span")
    for actual, expected in zip(platform_month, expected_months):
        fields = {key: value for key, value in expected.items() if key != "status_counts"}
        _compare_fields(actual, fields, f"platform_month {expected['purchase_month']}")
    statuses_month = defaultdict(dict)
    for row in _query(connection, "SELECT * FROM order_status_month"):
        statuses_month[_iso(row["purchase_month"])][row["order_status"]] = int(row["order_count"])
    for month in expected_months:
        key = month["purchase_month"]
        _fail_unless(statuses_month[key] == month["status_counts"], f"{key}: status coverage")
    quality_month = _query(connection, "SELECT * FROM platform_month_quality ORDER BY purchase_month")
    _fail_unless(len(quality_month) == len(profile["platform_month_quality"]), "Quality calendar span")
    for actual, expected in zip(quality_month, profile["platform_month_quality"]):
        fields = {key: expected[key] for key in ("purchase_month", *QUALITY_COLUMNS)}
        _compare_fields(actual, fields, f"platform_month_quality {expected['purchase_month']}")
    for name, order_key in (("review", "scope"), ("handoff", "rule_name")):
        expected_rows = sorted(profile[f"{name}_sensitivity"], key=lambda row: row[order_key])
        actual_rows = _query(connection, f"SELECT * FROM quality_{name}_sensitivity ORDER BY {order_key}")
        _fail_unless(len(actual_rows) == len(expected_rows), f"{name}: candidate rule coverage")
        for actual, expected in zip(actual_rows, expected_rows):
            _compare_fields(actual, expected, f"{name} sensitivity {expected[order_key]}")
    seller_month_totals = _query(connection, """
        SELECT purchase_month, SUM(gmv) AS gmv, SUM(freight_value) AS freight_value,
               SUM(item_count) AS item_count, COUNT(*) AS active_seller_count
        FROM seller_month GROUP BY purchase_month ORDER BY purchase_month
    """)
    traded_months = [row for row in expected_months if row["valid_order_count"]]
    _fail_unless(len(seller_month_totals) == len(traded_months), "Seller-month active coverage")
    for actual, expected in zip(seller_month_totals, traded_months):
        _compare_fields(actual, {field: expected[field] for field in actual}, "Seller-to-platform month tieout")
    for expected in profile["seller_month_samples"]:
        rows = _query(connection, """
            SELECT * FROM seller_month WHERE seller_id = %s AND purchase_month = %s
        """, (expected["seller_id"], expected["purchase_month"]))
        _fail_unless(len(rows) == 1, "Sampled seller-month row")
        expected_fields = {key: value for key, value in expected.items()
                           if key not in {"delivery_elapsed_seconds_total", "review_score_total"}}
        _compare_fields(rows[0], expected_fields,
                        f"Seller-month independent sample {expected['seller_id']} / {expected['purchase_month']}")
    zero_count = _scalar(connection, """
        SELECT COUNT(*) FROM seller_month
        WHERE NOT ((delivery_eligible_count = 0) <=> (delivery_late_rate IS NULL))
           OR NOT ((handoff_eligible_count = 0) <=> (handoff_late_rate IS NULL))
           OR NOT ((review_eligible_count = 0) <=> (low_review_rate IS NULL))
           OR NOT ((single_seller_order_count = 0) <=> (review_coverage IS NULL))
    """)
    _fail_unless(zero_count == 0, "Zero quality denominators yield NULL")
    grand_total = _query(connection, """
        SELECT SUM(price_valid) AS item_count, SUM(CASE WHEN price_valid = 1 THEN price END) AS gmv,
               COUNT(DISTINCT seller_id) AS active_seller_count
        FROM fact_order_items WHERE order_status = 'delivered' 
    """)[0]
    _compare_fields(grand_total, {field: profile["totals"][field] for field in grand_total},
                    "Exact independent raw-dataset GMV and seller scale")
    return grand_total


def _snapshot_fixture(connection):
    """Exercise the production snapshot and rollup with rollback-only boundary rows."""

    cutoff = datetime(2016, 8, 1, 12)
    purchased = datetime(2015, 7, 1, 12)
    day = timedelta(days=1)
    second = timedelta(seconds=1)
    earlier, later = purchased + day, purchased + 2 * day
    deadline_365 = purchased + 365 * day
    seller = f"{9100:032x}"
    scenarios = {
        # purchase, carrier, signature, item deadlines, expected completion, earliest and latest delay
        "purchase_at_cutoff": (cutoff, None, None, [None], None),
        "purchase_after_cutoff": (cutoff + second, None, None, [None], None),
        "latest_visible_review": (purchased, cutoff - second, cutoff, [earlier], (0, 1, 1)),
        "future_signature_keeps_handoff": (purchased, cutoff - second, cutoff + second, [earlier], (0, 1, 1)),
        "future_event_conflict": (purchased, cutoff + 2 * second, cutoff + second, [earlier], (0, None, None)),
        "visible_event_conflict": (purchased, cutoff - second, cutoff - 2 * second, [earlier], (1, None, None)),
        "missing_event_times": (purchased, None, None, [earlier], (0, None, None)),
        "handoff_at_cutoff": (purchased, cutoff, None, [earlier], (0, None, None)),
        "distinct_deadlines": (purchased, earlier + second, None, [earlier, later], (0, 1, 0)),
        "partial_deadline": (purchased, earlier + second, None, [earlier, None], (0, None, None)),
        "equal_handoff_and_deadline": (purchased, earlier, None, [earlier], (0, 0, 0)),
        "deadline_at_purchase": (purchased, purchased, None, [purchased], (0, 0, 0)),
        "deadline_before_purchase": (purchased, purchased, None, [purchased - second], (0, None, None)),
        "handoff_before_purchase": (purchased, purchased - second, None, [earlier], (0, None, None)),
        "deadline_at_day_365": (purchased, deadline_365, None, [deadline_365], (0, 0, 0)),
        "deadline_after_day_365": (purchased, deadline_365 + second, None, [deadline_365 + second], (0, None, None)),
    }
    fixture_ids = {name: f"{index:032x}" for index, name in enumerate(scenarios, 9000)}
    orders, items = [], []
    for name, (purchase, carrier, signature, deadlines, _) in scenarios.items():
        order_id = fixture_ids[name]
        orders.append((2_000_000 + len(orders), order_id, "delivered", purchase, carrier, signature))
        for pos, deadline in enumerate(deadlines, 1):
            items.append((2_000_000 + len(items), order_id, pos, seller, deadline))
    review_order = fixture_ids["latest_visible_review"]
    no_time_order = fixture_ids["missing_event_times"]
    review_id = f"{9900:032x}"
    review_rows = [
        (2_000_000, review_order, review_id, 2, purchased, cutoff - second),
        (2_000_001, review_order, review_id, 4, purchased, cutoff - second),
        (2_000_002, review_order, review_id, 1, purchased, cutoff),
        (2_000_003, review_order, review_id, 5, purchased, cutoff + second),
        (2_000_004, no_time_order, review_id, 3, purchased, None),
    ]
    results = {}
    savepoint = connection.begin_nested()
    try:
        connection.exec_driver_sql(
            "INSERT INTO raw_orders (source_row, order_id, order_status, order_purchase_timestamp, "
            "order_delivered_carrier_date, order_delivered_customer_date) VALUES (%s,%s,%s,%s,%s,%s)", orders,
        )
        connection.exec_driver_sql(
            "INSERT INTO raw_order_items (source_row, order_id, order_item_id, seller_id, shipping_limit_date) "
            "VALUES (%s,%s,%s,%s,%s)", items,
        )
        connection.exec_driver_sql(
            "INSERT INTO raw_order_reviews (source_row, order_id, review_id, review_score, "
            "review_creation_date, review_answer_timestamp) VALUES (%s,%s,%s,%s,%s,%s)", review_rows,
        )
        by_order = {row["order_id"]: row for row in _snapshot(connection, cutoff)}
        for name, (_, _, _, _, expected) in scenarios.items():
            row = by_order.get(fixture_ids[name])
            actual = None if row is None else (
                row["completed_before_cutoff"], row["handoff_late_earliest"], row["handoff_late_latest"],
            )
            _fail_unless(actual == expected, f"Fixture {name}: {actual!r} != {expected!r}")
            results[name] = "PASS"
        _fail_unless(by_order[review_order]["review_source_row"] == 2_000_001, "Rank only visible reviews")
        _fail_unless(by_order[review_order]["review_score"] == 4, "Stable source-row tie-break")
        _fail_unless(by_order[no_time_order]["review_score"] is None, "Missing review answer time")

        month = date(2017, 2, 1)
        sql = "SELECT active_seller_count, gmv, item_count FROM platform_month WHERE purchase_month = %s"
        reference = _query(connection, sql, (month,))[0]
        connection.exec_driver_sql(
            "INSERT INTO fact_order_items (order_id, order_item_id, seller_id, price, order_status, purchase_month, "
            "category_status, price_valid, freight_valid, shipping_limit_chronological, shipping_limit_valid) "
            "VALUES (%s, 1, %s, -1.00, 'delivered', %s, 'missing', 0, 0, 0, 0)",
            (review_order, seller, month),
        )
        revised = _query(connection, sql, (month,))[0]
        _compare_fields(revised, {**reference, "active_seller_count": reference["active_seller_count"] + 1},
                        "Seller with only ineligible price remains active")
        rounding = _query(connection, """
            SELECT CAST(CAST(1 AS DECIMAL(44,20)) / 2000000 AS DECIMAL(24,6)) AS aov,
                   CAST(CAST(-1 AS DECIMAL(44,20)) / 200000000 AS DECIMAL(24,8)) AS gmv_mom
        """)[0]
        _compare_fields(rounding, {"aov": "0.0000005", "gmv_mom": "-0.000000005"}, "Half-away ties")
    finally:
        savepoint.rollback()
    results.update(visible_review_precedes_equal_and_future_answers="PASS", missing_review_timestamp="PASS",
                   invalid_price_does_not_remove_active_seller="PASS", positive_and_negative_rounding_ties="PASS")
    return results



def validate_against_csv(connection, sources: dict[str, SourceInfo], profile: dict | None = None) -> dict:
    """Raise on any divergence and return the verified SQL counts and checks."""

    if profile is None:
        profile = profile_sources(sources)
    imported, primary_keys = _validate_raw(connection, sources, profile)
    core_counts = _validate_grains(connection, profile, primary_keys)
    snapshots = _validate_windows(connection, profile)
    boundaries = _snapshot_fixture(connection)
    duration = _query(connection, "SELECT * FROM platform_delivery_duration")[0]
    _compare_fields(duration, profile["delivery_duration"], "Independent common-population delivery mean/P50")
    totals = _validate_metrics(connection, profile)
    return _serializable({
        "raw_table_rows": imported, "core_table_rows": core_counts, "mysql_totals": totals,
        "independent_totals": profile["totals"], "order_snapshots": snapshots,
        "snapshot_fixture": boundaries, "delivery_duration": duration,
        "checks": {
            "input_fingerprints_schema_types_nulls_keys_refs_encoding": "PASS",
            "analysis_primary_keys_and_grains": "PASS",
            "no_item_and_multiple_seller_item_order_scopes": "PASS",
            "item_freight_payment_amount_and_join_reconciliation": "PASS",
            "calendar_months_order_status_spans_and_mom": "PASS",
            "last_and_first_review_and_handoff_sensitivity": "PASS",
            "independent_decimal_gmv_and_seller_scale": "PASS",
            "seller_month_aggregation_and_independent_sample": "PASS",
            "quality_sample_denominators_and_safe_nulls": "PASS",
            "same_day_next_day_and_point_in_time_visibility": "PASS",
            "snapshot_and_handoff_synthetic_boundary_cases": "PASS",
            "delivery_duration_mean_and_p50_common_sample": "PASS",
        },
    })
