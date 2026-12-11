"""Freeze interpretable merchant rules on development snapshots only."""

from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal
from math import ceil, sqrt
from typing import NamedTuple

import numpy as np

from src.phase3_features import ratio


VALUE_FIELDS = {"gmv":"w90_gmv", "orders":"w90_orders", "active_months":"active_last_three"}
CLASSES = ("A","B","C","D","U")


def wilson(events, observations, z=1.959963984540054):
    if not observations:
        return None,None
    p=events/observations
    divisor=1+z*z/observations
    center=p+z*z/(2*observations)
    margin=z*sqrt((p*(1-p)+z*z/(4*observations))/observations)
    return max(0,(center-margin)/divisor),min(1,(center+margin)/divisor)


def peer_totals(rows):
    return {"sellers":len({r["seller_id"] for r in rows}),"seller_cutoffs":len(rows),
            "handoff_n":sum(r["w90_handoff_n"] for r in rows),
            "handoff_events":sum(r["w90_handoff_events"] for r in rows),
            "review_n":sum(r["w90_review_n"] for r in rows),
            "low_events":sum(r["w90_low_review_events"] for r in rows)}


def basin(rows):
    return {key: sorted(r[column] for r in rows) for key,column in VALUE_FIELDS.items()}


def calibrate(development,cfg):
    trading=[row for row in development if row["w90_orders"]>0]
    by_category=defaultdict(list)
    for row in trading:
        by_category[row["main_category"]].append(row)
    pooled=peer_totals(trading)
    peer_rows=[]
    peers={}
    cat_values={}
    quality=cfg["quality"]
    for cat,rows in sorted(by_category.items()):
        totals=peer_totals(rows)
        use_cat=(cat not in {"[missing]","[no_recent_trade]"} and totals["sellers"]>=quality["min_peer_sellers"]
                 and min(totals["handoff_n"],totals["review_n"])>=quality["min_peer_events_per_metric"])
        peer_rows.append({"category":cat,"category_eligible":int(use_cat),**totals})
        if use_cat:
            peers[cat]=totals
            cat_values[cat]=basin(rows)
    peer_rows.append({"category":"[platform]","category_eligible":1,**pooled})
    for row in peer_rows:
        row["handoff_rate"]=ratio(row["handoff_events"],row["handoff_n"])
        row["low_rate"]=ratio(row["low_events"],row["review_n"])
    return trading,pooled,peers,cat_values,peer_rows


def percentile_score(row,values,weights):
    return sum(weights[key]*bisect_right(values[key],row[column])/len(values[key])
               for key,column in VALUE_FIELDS.items())


def assign(merchants,calibration,cfg,*,peer_mode="category",value_mode="platform",minimum=None,
           value_weights=None,quality_weights=None,value_quantile=None):
    dev,pooled,peers,category_ranges,_=calibration
    platform=basin(dev)
    value_weights=value_weights or cfg["value"]["weights"]
    quality_weights=quality_weights or cfg["quality"]["weights"]
    minimum=minimum or cfg["quality"]["minimum_orders_each_signal"]
    quantile=value_quantile or cfg["value"]["quantile"]
    z=cfg["quality"]["wilson_z"]

    def measure(row):
        values=category_ranges.get(row["main_category"],platform) if value_mode=="category" else platform
        return percentile_score(row,values,value_weights)

    threshold=float(np.quantile([measure(row) for row in dev],quantile))
    rows=[]
    for row in merchants:
        cat=row["main_category"]
        peer=peers.get(cat,pooled) if peer_mode=="category" else pooled
        benchmark=peer["handoff_events"]/peer["handoff_n"]
        review_benchmark=peer["low_events"]/peer["review_n"]
        h0,h1=wilson(row["w90_handoff_events"],row["w90_handoff_n"],z)
        r0,r1=wilson(row["w90_low_review_events"],row["w90_review_n"],z)
        sufficient=min(row["w90_handoff_n"],row["w90_review_n"])>=minimum
        handoff_gap=max(0,h0-benchmark) if h0 is not None else 0
        low_gap=max(0,r0-review_benchmark) if r0 is not None else 0
        risk=quality_weights["handoff"]*handoff_gap+quality_weights["review"]*low_gap
        score=measure(row)
        high_value=bool(row["w90_orders"] and score>=threshold)
        tier="U" if not sufficient else ("B" if risk>0 else "A") if high_value else ("D" if risk>0 else "C")
        reasons=[]
        if not sufficient:
            reasons.append("insufficient_handoff_or_review_sample")
        else:
            if handoff_gap>0:
                reasons.append("handoff_wilson_low_above_benchmark")
            if low_gap>0:
                reasons.append("review_wilson_low_above_benchmark")
        prev_30=ratio(row["w60_handoff_events"]-row["w30_handoff_events"],row["w60_handoff_n"]-row["w30_handoff_n"])
        diff=row["w30_handoff_rate"]-prev_30 if None not in (row["w30_handoff_rate"],prev_30) else None
        rows.append({**row,"value_score":score,"value_threshold":threshold,"value_is_high":int(high_value),
                     "peer_key":cat if peer is not pooled else "[platform]","peer_sellers":peer["sellers"],
                     "peer_handoff_n":peer["handoff_n"],"peer_review_n":peer["review_n"],
                     "handoff_benchmark":benchmark,"low_review_benchmark":review_benchmark,
                     "handoff_wilson_low":h0,"handoff_wilson_high":h1,
                     "review_wilson_low":r0,"review_wilson_high":r1,
                     "risk_signal_score":risk if sufficient else None,
                     "risk_reasons":";".join(reasons) or "adequate_sample_no_confirmed_excess",
                     "quality_minimum":minimum,"tier":tier,"prior_30d_handoff_rate":prev_30,
                     "recent_30d_handoff_change":diff})
    return rows,threshold


def counts(rows, label=""):
    total=len(rows)
    gmv=sum((r["w90_gmv"] for r in rows),Decimal(0))
    orders=sum(r["w90_orders"] for r in rows)
    output=[]
    for tier in CLASSES:
        group=[r for r in rows if r["tier"]==tier]
        amount=sum((r["w90_gmv"] for r in group),Decimal(0))
        prior=sum((r["w90_prior_gmv"] for r in group),Decimal(0))
        count=sum(r["w90_orders"] for r in group)
        samples={key:sum(r["w90_"+key] for r in group) for key in
                 ("handoff_n","handoff_events","late_n","late_events","review_n","low_review_events","quality_orders")}
        gmv_values=[float(r["w90_gmv"]) for r in group]
        output.append({"as_of":rows[0]["as_of"],"scenario":label,"tier":tier,"sellers":len(group),
                       "seller_share":ratio(len(group),total),"gmv":amount,"gmv_share":ratio(amount,gmv),
                       "orders":count,"orders_share":ratio(count,orders),"prior_gmv":prior,
                       "gmv_growth":ratio(amount-prior,prior),"avg_seller_gmv":ratio(amount,len(group)),
                       "gmv_p25":float(np.quantile(gmv_values,.25)) if group else None,
                       "gmv_p50":float(np.quantile(gmv_values,.50)) if group else None,
                       "gmv_p75":float(np.quantile(gmv_values,.75)) if group else None,
                       "avg_active_closed_months":ratio(sum(r["active_last_three"] for r in group),len(group)),
                       "recently_active_share":ratio(sum(r["w30_orders"]>0 for r in group),len(group)),
                       **samples,"handoff_rate":ratio(samples["handoff_events"],samples["handoff_n"]),
                       "delivery_late_rate":ratio(samples["late_events"],samples["late_n"]),
                       "low_review_rate":ratio(samples["low_review_events"],samples["review_n"]),
                       "review_coverage":ratio(samples["review_n"],samples["quality_orders"])})
    return output


def migration(classified,dev_dates):
    groups=[[r for r in classified if str(r["as_of"])==day] for day in dev_dates]
    results=[]
    for left,right in zip(groups,groups[1:]):
        current={r["seller_id"]:r["tier"] for r in right}
        transitions=defaultdict(int)
        for r in left:
            transitions[(r["tier"],current.get(r["seller_id"],"unobserved"))]+=1
        prior_ids={r["seller_id"] for r in left}
        for r in right:
            if r["seller_id"] not in prior_ids:
                transitions[("newly_observed",r["tier"])]+=1
        for (a,b),n in sorted(transitions.items()):
            results.append({"from":left[0]["as_of"],"to":right[0]["as_of"],"old_tier":a,"new_tier":b,"n":n})
    return results


def composition(rows):
    output=[]
    for dimension in ("main_category","seller_state","lifecycle_state"):
        grouped=defaultdict(list)
        for row in rows:
            grouped[(row["tier"],row[dimension] or "[unknown]")].append(row)
        for (tier,key),group in sorted(grouped.items()):
            output.append({"tier":tier,"dimension":dimension,"key":key,"sellers":len(group),
                           "gmv":sum((r["w90_gmv"] for r in group),Decimal(0)),
                           "orders":sum(r["w90_orders"] for r in group)})
    return output


def labels_for(sellers,matured,date,end,maturity,cfg):
    outcomes={row["seller_id"]:row for row in matured}
    results=[]
    for row in sellers:
        actual=outcomes.get(row["seller_id"],{})
        measures={key:int(actual.get(key,0)) for key in ("future_observed_orders","matured_single_completed",
                "handoff_n","handoff_events","delivery_n","delivery_events","review_n","low_review_events")}
        n=measures["handoff_n"]; x=measures["handoff_events"]
        if not measures["future_observed_orders"]:
            status="no_observed_purchases"
        elif not n:
            status="no_eligible_handoff"
        elif n<cfg["label"]["min_eligible_handoff_orders"]:
            status="insufficient_handoff"
        else:
            status="evaluable"
        reference=row["handoff_benchmark"]
        if status=="evaluable":
            label=int(x>=cfg["label"]["min_late_events"] and x/n>reference)
        else:
            label=None
        results.append({"as_of":date,"seller_id":row["seller_id"],"label_end_exclusive":end,
                        "matured_at_exclusive":maturity,"peer_key":row["peer_key"],"handoff_benchmark":reference,
                        "label_state":status,"high_future_handoff_risk":label,"future_handoff_rate":ratio(x,n),
                        "future_delivered_late_rate":ratio(measures["delivery_events"],measures["delivery_n"]),
                        "future_low_review_rate":ratio(measures["low_review_events"],measures["review_n"]),**measures})
    return results


def internal_check(rows,labels):
    merged={r["seller_id"]:r for r in labels if r["high_future_handoff_risk"] is not None}
    allowed=[r for r in rows if r["risk_signal_score"] is not None and r["seller_id"] in merged]
    top=ceil(len(allowed)*.10)
    events=sum(merged[r["seller_id"]]["high_future_handoff_risk"] for r in allowed)
    results=[]
    for model,metric in (("historical_raw_handoff","w90_handoff_rate"),("wilson_peer_excess","risk_signal_score")):
        selected=sorted(allowed,key=lambda r:(-r[metric],r["seller_id"]))[:top]
        hits=sum(merged[r["seller_id"]]["high_future_handoff_risk"] for r in selected)
        results.append({"as_of":rows[0]["as_of"],"rule":model,"common_sellers":len(allowed),
                       "high_risk_sellers":events,"k":top,"hits":hits,
                       "precision_at_k":ratio(hits,top),"recall_at_k":ratio(hits,events),
                       "base_risk_rate":ratio(events,len(allowed))})
    return results



OPERATIONAL_RULES = {
    "historical_raw_handoff": "w90_handoff_rate",
    "handoff_wilson_peer_excess": "handoff_wilson_excess",
    "wilson_peer_excess": "risk_signal_score",
}
UNEVALUABLE_STATES = (
    "no_observed_purchases", "no_eligible_handoff", "insufficient_handoff", "missing_label_record",
)


def quality_signals(row):
    """Assess each quality signal using its own historical denominator and peer reference."""
    minimum = row["quality_minimum"]
    handoff_ok = row["w90_handoff_n"] >= minimum
    review_ok = row["w90_review_n"] >= minimum
    return {
        "handoff_sample_sufficient": int(handoff_ok),
        "review_sample_sufficient": int(review_ok),
        "independent_handoff_risk": (
            int(row["handoff_wilson_low"] > row["handoff_benchmark"]) if handoff_ok else None
        ),
        "independent_review_risk": (
            int(row["review_wilson_low"] > row["low_review_benchmark"]) if review_ok else None
        ),
    }


class OperationalRank(NamedTuple):
    as_of: str
    rule: str
    rank: int
    selected: int
    seller_id: str
    ranking_score: float
    w90_handoff_n: int
    w90_review_n: int
    quality_minimum: int
    w90_handoff_rate: float
    handoff_wilson_low: float
    handoff_benchmark: float
    handoff_wilson_excess: float
    risk_signal_score: float


def operational_rank(rows):
    """Freeze each ranking and shortlist for a single cutoff using historical fields only."""
    candidates = []
    for row in rows:
        minimum = row["quality_minimum"]
        if min(row["w90_handoff_n"], row["w90_review_n"]) < minimum:
            continue
        candidates.append({
            **{key: row[key] for key in ("seller_id", "quality_minimum", "w90_handoff_n", "w90_review_n",
                                          "w90_handoff_rate", "handoff_wilson_low", "handoff_benchmark",
                                          "risk_signal_score")},
            "handoff_wilson_excess": max(0.0, row["handoff_wilson_low"] - row["handoff_benchmark"]),
        })
    k = (len(candidates) + 9) // 10
    return tuple(
        OperationalRank(str(rows[0]["as_of"]), rule, rank, int(rank <= k),
                        ranking_score=row[field], **row)
        for rule, field in OPERATIONAL_RULES.items()
        for rank, row in enumerate(sorted(candidates, key=lambda r: (-r[field], r["seller_id"])), 1)
    )


def evaluate_operational(frozen, labels):
    """Match future evidence to already frozen ranks, retaining unknown labels."""
    by_key = {}
    for label in labels:
        key = str(label["as_of"]), label["seller_id"]
        if key in by_key:
            raise ValueError(f"Duplicate future risk label: {key}")
        by_key[key] = label

    roster = []
    for rank in frozen:
        label = by_key.get((rank.as_of, rank.seller_id), {})
        roster.append({
            **rank._asdict(),
            "label_state": label.get("label_state", "missing_label_record"),
            "high_future_handoff_risk": label.get("high_future_handoff_risk"),
            "label_end_exclusive": label.get("label_end_exclusive"),
            "matured_at_exclusive": label.get("matured_at_exclusive"),
            "future_observed_orders": label.get("future_observed_orders"),
            "future_matured_single_completed": label.get("matured_single_completed"),
            "future_handoff_n": label.get("handoff_n"),
            "future_handoff_events": label.get("handoff_events"),
        })

    comparison = []
    for rule in OPERATIONAL_RULES:
        pool = [row for row in roster if row["rule"] == rule]
        if not pool:
            continue
        selected = [row for row in pool if row["selected"]]
        k = len(selected)
        assessable = sum(row["label_state"] == "evaluable" for row in selected)
        hits = sum(row["high_future_handoff_risk"] == 1 for row in selected)
        pool_hits = sum(row["high_future_handoff_risk"] == 1 for row in pool)
        comparison.append({
            "as_of": pool[0]["as_of"], "rule": rule, "candidate_pool": "historical_dual_sample_sufficient",
            "candidate_pool_sellers": len(pool),
            "candidate_pool_label_evaluable": sum(row["label_state"] == "evaluable" for row in pool),
            "candidate_pool_confirmed_high_risk": pool_hits,
            "k": k, "selected_label_evaluable": assessable, "selected_label_not_evaluable": k - assessable,
            **{state: sum(row["label_state"] == state for row in selected) for state in UNEVALUABLE_STATES},
            "selected_label_evaluable_rate": ratio(assessable, k),
            "confirmed_hits": hits, "precision_among_evaluable": ratio(hits, assessable),
            "confirmed_hits_over_selected": ratio(hits, k),
            "coverage_of_pool_confirmed_high_risk": ratio(hits, pool_hits),
            "selected_future_handoff_n": sum(row["future_handoff_n"] or 0 for row in selected),
            "selected_future_handoff_events": sum(row["future_handoff_events"] or 0 for row in selected),
        })
    return comparison, roster


def independent_quality_tables(rows, candidate_date):
    evidence_fields = ("seller_id", "as_of", "tier", "quality_minimum", "w90_orders", "w90_gmv",
                       "value_is_high", "peer_key", "w90_handoff_n", "w90_handoff_events",
                       "handoff_wilson_low", "handoff_benchmark", "w90_review_n",
                       "w90_low_review_events", "review_wilson_low", "low_review_benchmark")
    evidence = [{**{key: row[key] for key in evidence_fields}, **quality_signals(row)} for row in rows]
    latest = [row for row in evidence if str(row["as_of"]) == candidate_date]
    unknown = [row for row in latest if row["tier"] == "U"]
    high_value = [row for row in unknown if row["value_is_high"]]
    high_gmv = sum((row["w90_gmv"] for row in high_value), Decimal(0))
    total_gmv = sum((row["w90_gmv"] for row in latest), Decimal(0))
    audit = [{
        "as_of": candidate_date, "u_sellers": len(unknown),
        "both_samples_insufficient": sum(not (row["handoff_sample_sufficient"] or row["review_sample_sufficient"])
                                         for row in unknown),
        "handoff_only_sufficient": sum(row["handoff_sample_sufficient"] and not row["review_sample_sufficient"]
                                       for row in unknown),
        "review_only_sufficient": sum(row["review_sample_sufficient"] and not row["handoff_sample_sufficient"]
                                      for row in unknown),
        "high_value_sellers": len(high_value), "high_value_gmv": high_gmv, "all_sellers_gmv": total_gmv,
        "high_value_share_of_all_gmv": ratio(high_gmv, total_gmv),
        "independent_handoff_risk_sellers": sum(row["independent_handoff_risk"] == 1 for row in unknown),
        "independent_review_risk_sellers": sum(row["independent_review_risk"] == 1 for row in unknown),
        "any_independent_risk_sellers": sum(
            1 in (row["independent_handoff_risk"], row["independent_review_risk"]) for row in unknown),
        "no_confirmed_orders_90d_sellers": sum(row["w90_orders"] == 0 for row in unknown),
    }]
    return evidence, audit


def sensitivity(merchants,base,calibration,cfg):
    scenarios=(("main",{}),("minimum_8",{"minimum":8}),("minimum_15",{"minimum":15}),
               ("platform_quality",{"peer_mode":"platform"}),("category_value",{"value_mode":"category"}),
               ("value_p70",{"value_quantile":.70}),("value_p80",{"value_quantile":.80}),
               ("alternative_value_weights",{"value_weights":{"gmv":.45,"orders":.40,"active_months":.15}}),
               ("equal_risk_weights",{"quality_weights":{"handoff":.50,"review":.50}}))
    ids={r["seller_id"]:r["tier"] for r in base}
    out=[]
    candidates=[]
    for name,settings in scenarios:
        rows,cut=assign(merchants,calibration,cfg,**settings)
        for r in counts(rows,name):
            out.append({**r,"threshold":cut,"different_tiers":sum(t["tier"]!=ids[t["seller_id"]] for t in rows)})
        eligible=sorted((r for r in rows if r["tier"]=="B"),
                        key=lambda r:(-r["risk_signal_score"],-r["w90_gmv"],r["seller_id"]))
        candidates.append({"scenario":name,"B_sellers":len(eligible),
                           "top10_sellers":[r["seller_id"] for r in eligible[:10]]})
    return out,candidates
