"""Turn the accepted May profiles and order evidence into candidate operating actions."""

from collections import Counter, defaultdict

import numpy as np

from src.phase3_features import brl, cents, ratio
from src.phase3_risk import quality_signals


def strategy_matrix(policy):
    rules = policy["strategy"]
    c_growth = rules["c_growth_floor"]
    a_decline = rules["a_order_decline_alert"]
    c_orders, c_months = rules["c_min_recent_orders"], rules["c_min_active_months"]
    units = policy["simulation"]["units"]
    rows = [
        ("A_monitor", "A", "高价值且双质量样本充分，未触发风险", "离开 A；出现风险改走 B/D，规模下滑则复核趋势",
         "稳定核心供给", f"监控主营品类与交易频次；有可比基数且 30 日订单环比 ≤ {a_decline:.0%} 时确认缺货、活动或渠道变化",
         "商家经理；每周监测，重点时期提前两周复核", "近30日订单频次、品类覆盖、在售及售后反馈",
         "交运延迟率、低评分率、GMV、取消率", units["light_reminder"], "历史订单缺少库存和外部活动记录；待运营核实"),
        ("B_handoff", "B", "仅交运 Wilson 下界超过冻结基准", "两轮复核有充分样本且本项不超基准；双风险触发时切换流程",
         "降低有证据的交运延迟", "核查接单、备货、揽收、周末班次和物流扫描；约定节点改善并给出提醒",
         "履约运营；首周排查，周更 30 日及 60 日复盘", "合格交运延迟率和延迟数，附分母",
         "订单量、GMV、取消率、交付 P90、低评分率", units["handoff_coaching"], "交接扫描时间含外部物流因素；责任需额外记录"),
        ("B_review", "B", "仅低评分 Wilson 下界超过冻结基准", "两轮复核有充分样本且本项不超基准；新交运信号触发时切换流程",
         "区分差评来源并改善服务流程", "先拆评价时间和超期状态；回查商品承诺、售后等待、包装与准时单投诉；跟进主题证据",
         "服务体验运营；首周分流，30 日及 60 日复盘", "低评分率、有效评价数、签收后差评触点",
         "评价覆盖、准时单低评分、交付 P90、订单、GMV", units["handoff_coaching"], "评价覆盖和时序有选择偏差；商品原因需人工核实"),
        ("B_dual", "B", "交运与低评分均触发", "单项证据解除后走对应单项，双项均复核通过后结束辅导",
         "保护高经营规模并分离两类问题", "并行查交运与差评；优先核实共同异常路线和履约节点，指定交接、客服和品类责任人",
         "履约与服务体验运营；每周双线复盘，30/60 日归因核实", "交运延迟率及差评率，分别披露事件和分母",
         "GMV、取消率、交付 P90、评价覆盖", units["dual_diagnosis"], "共同出现只能发现线索，记录时间与任务边界"),
        ("C_growth", "C", f"近30日订单≥{c_orders}，近90日活跃月≥{c_months}，有可比基数且 GMV 增长≥{c_growth:.0%}",
         "满足价值门槛转 A/B；连续两轮不满足成长观察或触发风险",
         "低成本识别供给潜力", "按主营品类、频次和持续经营做同类诊断；发送商品完善、库存及服务自助建议",
         "商家成长运营；每月评估", "近30日订单、GMV 增长、90日活跃月数",
         "交运延迟率、低评分率、取消率", units["light_reminder"], "增长比较需前期基数，季节性及商家外部渠道不可见"),
        ("C_observe", "C", "其余 C 层商家", "达到成长观察规则或主层级变化",
         "维持基础服务，持续观察", "提供基础自助材料，监测近期频次、主营品类与持续经营",
         "商家成长运营；月度复核", "确认订单数、是否恢复交易", "取消率、质量分母", units["light_reminder"], "较少历史交易使增长率和质量估计不稳定"),
        ("D_standard", "D", "较低价值且至少一项触发", "连续两轮证据缓解；扩大影响或持续异常转人工核验",
         "以低成本触达排查可改善问题", "按现存风险提示规则和自助辅导；跟踪商家响应和重复出现的告警",
         "商家支持；每两周巡检", "有效交运、低评分事件及改进任务完成率",
         "GMV、订单、取消率、评价覆盖", units["light_reminder"], "低 GMV 受规模与可见渠道影响，人工资源按实际问题和影响升级"),
        ("U_signal", "U", "至少一项独立质量信号触发", "样本充足进入主分层；本项证据消失回观察",
         "尽早核查单项质量信号", "看活跃、订单量与独立信号；优先对仍活跃且影响较大的商家做轻量核查",
         "服务或履约运营；每两周复核样本及触达必要性", "单项合格样本和事件、确认活跃",
         "确认订单数、另一项样本量", units["light_reminder"], "另一项可能未知，信号不改写主层级"),
        ("U_value", "U", "有近90日确认成交且达到历史价值门槛，且未触发独立信号",
         "新质量证据出现转专项；近期活动达资格进入常规监测；无成交转观察",
         "优先补足高影响商家的质量证据", "确认近期交易及经营意愿；补查交接记录、评价覆盖并轻量触达",
         "商家支持；每月更新", "有效分母、近30日交易与触达反馈",
         "GMV、订单、取消率", units["light_reminder"], "规模证据是历史90日，当前运营资格需重新确认"),
        ("U_inactive", "U", f"近{rules['u_missing_trade_days']}日无确认成交",
         "新确认交易及有效样本出现后重判", "识别可能恢复交易的商家",
         "保留低频观察，必要时发通用自助资料；复核是否暂停或源记录未成熟",
         "商家支持；每月观察", "重新出现确认交易、质量分母",
         "消息退订、投诉、人工耗时", units["light_reminder"], "无可见成交既可能不交易，也可能未达到时点签收规则"),
        ("U_observe", "U", "有确认交易，质量样本不足，规模和单项信号均未达优先条件",
         "样本补齐、出现单项信号或达到规模门槛后重判", "补样本与保持低成本监测",
         "优先监测分母变化与品类，按实际咨询提供自助说明", "商家支持；每月观察",
         "双质量有效分母、近30/90日订单", "取消率、商家触达负担",
         units["light_reminder"], "空白质量表示证据不足"),
    ]
    fields = ("strategy", "tier", "entry", "exit", "goal", "actions", "owner_and_cadence", "primary_metrics",
              "guardrails", "assumed_units_per_seller", "data_limit")
    return [dict(zip(fields, row, strict=True)) for row in rows]


def allocate_strategy(row, policy):
    signals = quality_signals(row)
    handoff, review = (signals[f"independent_{metric}_risk"] for metric in ("handoff", "review"))
    tier = row["tier"]
    if tier == "B":
        return "B_dual" if handoff and review else "B_handoff" if handoff else "B_review"
    if tier == "U":
        if not row["w90_orders"]:
            return "U_inactive"
        if handoff or review:
            return "U_signal"
        return "U_value" if row["value_is_high"] else "U_observe"
    if tier == "C":
        limits = policy["strategy"]
        if (row["w30_orders"] >= limits["c_min_recent_orders"] and row["active_last_three"] >= limits["c_min_active_months"]
                and row["w30_gmv_growth"] is not None and row["w30_gmv_growth"] >= limits["c_growth_floor"]):
            return "C_growth"
        return "C_observe"
    return "A_monitor" if tier == "A" else "D_standard"


def order_evidence(orders, cutoff):
    reviews = defaultdict(lambda: [0, 0])
    routes = defaultdict(list)
    for row in orders:
        route = (row["seller_state"] or "[unknown]", row["customer_state"] or "[unknown]")
        routes[route].append(row)
        if row["review_score"] is None:
            continue
        timing = row["review_timing"]
        late = row["delivery_late"]
        promise = "late" if late == 1 else "on_time" if late == 0 else "unknown_promise"
        values = reviews[row["seller_id"], timing, promise]
        values[0] += 1
        values[1] += int(row["review_score"] <= 2)
    review_rows = [{"as_of": cutoff, "seller_id": seller, "review_timing": timing, "delivery_status": promise,
                    "review_n": n, "low_review_events": low, "low_review_rate": ratio(low, n)}
                   for (seller, timing, promise), (n, low) in sorted(reviews.items())]
    route_rows = []
    for (origin, destination), values in sorted(routes.items()):
        elapsed = [r["delivery_seconds"] / 86400 for r in values]
        transport = [r["post_handoff_seconds"] / 86400 for r in values if r["post_handoff_seconds"] is not None]
        promised = [r["promised_days"] for r in values if r["promised_days"] is not None]
        late = [r["delivery_late"] for r in values if r["delivery_late"] is not None]
        stars = [r["review_score"] for r in values if r["review_score"] is not None]
        route_rows.append({
            "as_of": cutoff, "origin_state": origin, "destination_state": destination, "orders": len(values),
            "gmv": brl(sum(cents(row["gmv"]) for row in values)),
            "elapsed_p50_days": round(float(np.quantile(elapsed, .50)), 8),
            "elapsed_p90_days": round(float(np.quantile(elapsed, .90)), 8),
            "post_handoff_n": len(transport),
            "post_handoff_p50_days": round(float(np.quantile(transport, .50)), 8) if transport else None,
            "post_handoff_p90_days": round(float(np.quantile(transport, .90)), 8) if transport else None,
            "promised_days_average": ratio(sum(promised), len(promised)),
            "delivery_n": len(late), "late_deliveries": sum(late), "late_delivery_rate": ratio(sum(late), len(late)),
            "review_n": len(stars), "low_reviews": sum(s <= 2 for s in stars),
            "low_review_rate": ratio(sum(s <= 2 for s in stars), len(stars)),
        })
    return review_rows, route_rows


def strategy_tables(profiles, orders, policy):
    case_snapshot = policy["windows"]["case_snapshot"]
    matrix = strategy_matrix(policy)
    action = {r["strategy"]: r for r in matrix}
    reviews, routes = order_evidence(orders, case_snapshot)
    by_review = {(r["seller_id"], r["review_timing"], r["delivery_status"]): r for r in reviews}
    profiles = sorted(profiles, key=lambda r: (r["tier"], -(r["risk_signal_score"] or 0), -r["w90_gmv"], r["seller_id"]))
    assignments, diagnosis = [], []
    for row in profiles:
        strategy = allocate_strategy(row, policy)
        signals = quality_signals(row)
        decline = row["w30_order_growth"]
        base = {
            "as_of": case_snapshot, "seller_id": row["seller_id"], "tier": row["tier"], "strategy": strategy,
            "main_category": row["main_category"], "seller_state": row["seller_state"], "lifecycle_state": row["lifecycle_state"],
            "active_last_three": row["active_last_three"], "days_since_last_purchase": row["days_since_last_purchase"],
            "value_is_high": row["value_is_high"], "w30_gmv_growth": row["w30_gmv_growth"], "w30_order_growth": decline,
            "a_frequency_alert": int(row["tier"] == "A" and decline is not None and decline <= policy["strategy"]["a_order_decline_alert"]),
            "w30_orders": row["w30_orders"], "w30_gmv": row["w30_gmv"], "w90_orders": row["w90_orders"],
            "w90_gmv": row["w90_gmv"], **signals,
        }
        assignments.append(base)
        if row["tier"] != "B" and strategy != "U_signal":
            continue
        n = int(policy["strategy"]["case_ids_prefix_length"])
        details = {
            **base, "seller_alias": row["seller_id"][:n],
            **{f"w{window}_{field}": row[f"w{window}_{field}"] for window in policy["lookbacks"]
               for field in ("handoff_events", "handoff_n", "handoff_rate")},
            "w90_review_n": row["w90_review_n"], "w90_low_review_events": row["w90_low_review_events"],
            "w90_low_review_rate": row["w90_low_review_rate"], "w90_quality_orders": row["w90_quality_orders"],
            "w90_review_coverage": row["w90_review_coverage"], "w90_quality_orders_without_review": row["w90_quality_orders"] - row["w90_review_n"],
            "handoff_benchmark": row["handoff_benchmark"], "handoff_wilson_low": row["handoff_wilson_low"],
            "low_review_benchmark": row["low_review_benchmark"], "review_wilson_low": row["review_wilson_low"],
            "risk_signal_score": row["risk_signal_score"], "recent_30d_handoff_change": row["recent_30d_handoff_change"],
        }
        for timing in ("before_delivery", "at_or_after_delivery"):
            for promise in ("late", "on_time", "unknown_promise"):
                values = by_review.get((row["seller_id"], timing, promise), {})
                details[f"{timing}_{promise}_n"] = values.get("review_n", 0)
                details[f"{timing}_{promise}_low"] = values.get("low_review_events", 0)
        diagnosis.append({**details, "diagnostic_steps": action[strategy]["actions"],
                          "assumed_units": action[strategy]["assumed_units_per_seller"]})
    selected_cases = []
    for key, size in (("B_handoff", 2), ("B_review", 2), ("B_dual", 2), ("U_signal", 1)):
        rows = [r for r in diagnosis if r["strategy"] == key]
        selected_cases.extend(rows[:size])
    counts = Counter(row["strategy"] for row in assignments)
    summary = []
    for row in matrix:
        current = [r for r in assignments if r["strategy"] == row["strategy"]]
        summary.append({"as_of": case_snapshot, "tier": row["tier"], "strategy": row["strategy"],
                        "sellers": counts[row["strategy"]], "w90_gmv": sum(r["w90_gmv"] for r in current),
                        "w30_active": sum(r["w30_orders"] > 0 for r in current)})
    return {
        "seller_strategy_matrix": matrix, "may_strategy_assignments": assignments,
        "may_strategy_counts": summary, "may_diagnosis_roster": diagnosis, "may_anonymous_cases": selected_cases,
        "may_review_timing_evidence": reviews, "may_route_monitor": routes,
    }
