"""Descriptive merchant productivity, rank stability and order-level service diagnostics."""

from datetime import timedelta
import math

import numpy as np
import pandas as pd

from src.phase3_features import brl, cents, frame, ratio


EPISODES = (("2017-10","2017-11"), ("2018-02","2018-03"))
HEAD_ANCHORS = ("2018-05-01","2018-06-01","2018-07-01","2018-08-01")


def productivity(month_rows, history, items):
    data = frame(month_rows)
    data["month"] = pd.to_datetime(data["purchase_month"]).dt.strftime("%Y-%m")
    data["cents"] = data["gmv"].map(cents)
    data = data.set_index(["month", "seller_id"]).sort_index()
    aggregates, detail, structure, size, mixes = [], [], [], [], []
    for before, after in (("2018-05", "2018-06"), ("2018-06", "2018-07")):
        first, last = data.loc[before], data.loc[after]
        a, b = set(first.index), set(last.index)
        groups = {"both": a & b, "current_only": b-a, "prior_only": a-b}
        for label, merchants in groups.items():
            old = first.reindex(sorted(merchants)).fillna(0)
            new = last.reindex(sorted(merchants)).fillna(0)
            values = {"prior_month": before, "month": after, "seller_group": label, "seller_count": len(merchants)}
            sums = {}
            for prefix, selected in (("prior", old), ("current", new)):
                gmv, n = int(selected["cents"].sum()), int(selected["valid_order_count"].sum())
                sums[prefix] = gmv
                values.update({prefix+"_gmv": brl(gmv), prefix+"_orders": n,
                               prefix+"_items": int(selected["item_count"].sum()),
                               prefix+"_avg_seller_gmv": ratio(brl(gmv), len(merchants)),
                               prefix+"_aov": ratio(brl(gmv), n),
                               prefix+"_orders_per_seller": ratio(n,len(merchants))})
            values["delta_gmv"] = brl(sums["current"]-sums["prior"])
            aggregates.append(values)
            for seller in sorted(merchants):
                detail.append({"prior_month": before,"month":after,"seller_id":seller,"seller_group":label,
                               "prior_gmv":brl(old.loc[seller,"cents"]),"current_gmv":brl(new.loc[seller,"cents"])})
        common = sorted(groups["both"])
        averages = (first["cents"].mean()/100, last["cents"].mean()/100,
                    first.loc[common,"cents"].mean()/100, last.loc[common,"cents"].mean()/100)
        a0,a1,c0,c1=averages
        mixes.append({"prior_month":before,"month":after,"prior_all_sellers":len(a),"current_all_sellers":len(b),
                      "prior_all_avg":a0,"current_all_avg":a1,"prior_common_avg":c0,"current_common_avg":c1,
                      "total_change":a1-a0,"common_seller_change":c1-c0,
                      "composition_gap_change":(a1-c1)-(a0-c0)})
        cohort = history.loc[history["seller_id"].isin(common)
                     & history["purchase_month"].dt.strftime("%Y-%m").isin([before,after]),
                     ["seller_id","order_id","purchase_month"]]
        lines = items.merge(cohort,on=["seller_id","order_id"],validate="many_to_one")
        lines["month"] = lines["purchase_month"].dt.strftime("%Y-%m")
        by_category = lines.groupby(["month","category"])["gmv_cents"].sum().unstack(0,fill_value=0)
        totals=by_category.sum()
        for cat,row in by_category.iterrows():
            structure.append({"prior_month":before,"month":after,"category":cat,
                              "prior_gmv":brl(row[before]),"current_gmv":brl(row[after]),
                              "delta_gmv":brl(row[after]-row[before]),"prior_share":ratio(row[before],totals[before]),
                              "current_share":ratio(row[after],totals[after])})
        ordered=first.loc[common].reset_index().sort_values(["cents","seller_id"])
        for index, quartile in enumerate(np.array_split(ordered["seller_id"].to_numpy(),4),1):
            gm0=first.loc[quartile,"cents"].sum();gm1=last.loc[quartile,"cents"].sum()
            size.append({"prior_month":before,"month":after,"prior_size_quartile":index,
                         "matched_sellers":len(quartile),"prior_gmv":brl(gm0),"current_gmv":brl(gm1),
                         "delta_gmv":brl(gm1-gm0)})
    return {"seller_productivity_cohorts":aggregates,"seller_productivity_members":detail,
            "seller_productivity_mix":mixes,"seller_productivity_categories":structure,
            "seller_productivity_sizes":size}


def head_stability(history, items):
    watch = items.loc[items["category"].eq("relogios_presentes")].merge(
        history[["seller_id","order_id","purchased_at"]],on=["seller_id","order_id"],validate="many_to_one")
    records,moves=[],[]
    for area, trades in (("platform",history),("watches_gifts",watch)):
        previous=None
        for date in HEAD_ANCHORS:
            cutoff=pd.Timestamp(date)
            part=trades.loc[trades["purchased_at"].between(cutoff-timedelta(days=30),cutoff,inclusive="left")]
            ranked=(part.groupby("seller_id").agg(gmv_cents=("gmv_cents","sum"),orders=("order_id","nunique"))
                    .reset_index().sort_values(["gmv_cents","seller_id"],ascending=[False,True]).reset_index(drop=True))
            ranked["rank"]=ranked.index+1
            ranked=ranked.set_index("seller_id")
            cap=math.ceil(len(ranked)*0.10)
            top=set(ranked.iloc[:cap].index)
            row={"scope":area,"anchor":date,"window_start":(cutoff-timedelta(days=30)).date(),
                 "active_sellers":len(ranked),"head_count":cap,
                 "head_share":ratio(ranked.iloc[:cap]["gmv_cents"].sum(),ranked["gmv_cents"].sum()),
                 "prior_anchor":None,"prior_head_active":None,"overlap":None,
                 "jaccard":None,"prior_head_share_here":None,"challengers":None}
            if previous:
                last_date,last,last_top=previous
                row.update({"prior_anchor":last_date,"prior_head_active":len(last_top & set(ranked.index)),
                            "overlap":len(last_top & top),"jaccard":ratio(len(last_top & top),len(last_top | top)),
                            "prior_head_share_here":ratio(ranked.reindex(sorted(last_top))["gmv_cents"].sum(),ranked["gmv_cents"].sum()),
                            "challengers":len(top-last_top)})
                for seller in sorted(top|last_top):
                    old=last.loc[seller] if seller in last.index else None
                    new=ranked.loc[seller] if seller in ranked.index else None
                    moves.append({"scope":area,"prior_anchor":last_date,"anchor":date,"seller_id":seller,
                                  "prior_rank":int(old["rank"]) if old is not None else None,
                                  "rank":int(new["rank"]) if new is not None else None,
                                  "was_head":int(seller in last_top),"is_head":int(seller in top),
                                  "prior_gmv":brl(old["gmv_cents"]) if old is not None else None,
                                  "gmv":brl(new["gmv_cents"]) if new is not None else None,
                                  "prior_orders":int(old["orders"]) if old is not None else None,
                                  "orders":int(new["orders"]) if new is not None else None})
            records.append(row)
            previous=(date,ranked,top)
    return records,moves


def duration(values, pct=None):
    present=values.dropna()
    if present.empty:
        return None
    return float(present.mean() if pct is None else present.quantile(pct))/86400


def quality_summary(rows):
    consistent = rows.loc[rows["pre_seconds"].notna() & rows["post_seconds"].notna()]
    result={"orders":len(rows),"triple_n":len(consistent),
            "triple_coverage":ratio(len(consistent),len(rows)),
            "delivery_n":int(rows["delivery_seconds"].count()),
            "delivery_p50":duration(rows["delivery_seconds"],0.5),
            "late_n":int(rows["delivered_late"].count()),"late_events":int(rows["delivered_late"].sum()),
            "handoff_n":int(rows["handoff_late"].count()),"handoff_events":int(rows["handoff_late"].sum()),
            "review_n":int(rows["review_score"].count()),"low_review_events":int(rows["low_review"].sum()),
            "mean_review":ratio(rows["review_score"].sum(),rows["review_score"].count()),
            "promise_n":int(rows["promise_days"].count()),
            "mean_promise_days":float(rows["promise_days"].mean()) if rows["promise_days"].count() else None,
            "deviation_n":int(rows["deviation_days"].count()),
            "mean_deviation_days":float(rows["deviation_days"].mean()) if rows["deviation_days"].count() else None}
    result["late_rate"]=ratio(result["late_events"],result["late_n"])
    result["handoff_rate"]=ratio(result["handoff_events"],result["handoff_n"])
    result["low_review_rate"]=ratio(result["low_review_events"],result["review_n"])
    result["review_coverage"]=ratio(result["review_n"],len(rows))
    for label,column in (("pre","pre_seconds"),("post","post_seconds"),("total","delivery_seconds")):
        for suffix,q in (("mean",None),("p50",0.5),("p90",0.9)):
            result[f"{label}_{suffix}"]=duration(consistent[column],q)
    return result


def fulfillment(raw, ranks, timing, wilson):
    data=frame(raw)
    data["month"]=pd.to_datetime(data["purchase_month"]).dt.strftime("%Y-%m")
    data=data.merge(frame(ranks)[["seller_id","size_quartile","period_head"]],on="seller_id",how="left",validate="many_to_one")
    data["size"]=data["size_quartile"].map(lambda i: f"Q{int(i)}" if pd.notna(i) else "unassigned")
    data["state_pair"]=data["seller_state"].fillna("?")+"→"+data["customer_state"].fillna("?")
    data["deviation_band"]=pd.cut(data["deviation_days"],[-np.inf,0,3,7,np.inf],
                                 labels=["on_time","late_1_3","late_4_7","late_8_plus"]).astype(object).fillna("unknown")
    data["handoff_status"]=data["handoff_late"].map({0:"on_time",1:"late"}).fillna("unknown")
    data["head_status"]=data["period_head"].map({0:"others",1:"period_head"}).fillna("unassigned")
    single=data.loc[data["is_single_seller"].eq(1)]
    months={x for pair in EPISODES for x in pair}
    episode=data.loc[data["month"].isin(months)]
    episode_single=single.loc[single["month"].isin(months)]
    by=[]
    for label, filt, dimensions in (
        ("route",single,["route"]),("state_pair",single,["state_pair"]),
        ("category_route",single.loc[single["category"].ne("[multiple]")],["category","route"]),
        ("size",single,["size"]),("size_route",single,["size","route"]),
        ("category",single.loc[single["category"].ne("[multiple]")],["category"]),
        ("head",single,["head_status"]),("monthly",data,["month"]),
        ("episode_category",episode,["month","category"]),
        ("episode_route",episode,["month","route"]),
        ("episode_size",episode,["month","size"]),
    ):
        for names,rows in filt.groupby(dimensions,sort=True,observed=True):
            key=names if isinstance(names,tuple) else (names,)
            by.append({"grouping":label,"key":key[0],"subkey":key[1] if len(key)>1 else None,
                       **quality_summary(rows)})
    pooled=[]
    variants={"all":data[["order_id","review_score"]].dropna()}
    t=frame(timing)
    variants.update({key:r[["order_id","review_score"]] for key,r in t.groupby("review_timing")})
    for label, base, col in (("deviation",data,"deviation_band"),
                              ("handoff",single,"handoff_status"),("category",single,"category"),
                              ("head",single,"head_status")):
        denoms=base[col].value_counts()
        for variant,review in variants.items():
            joined=base[["order_id",col]].merge(review,on="order_id",validate="one_to_one")
            for key, subset in joined.groupby(col):
                n=len(subset)
                events=int(subset["review_score"].le(2).sum())
                lower,upper=wilson(events,n)
                pooled.append({"grouping":label,"key":key,"variant":variant,"orders":int(denoms[key]),
                               "review_n":n,"low_events":events,"low_rate":ratio(events,n),
                               "coverage":ratio(n,denoms[key]),"wilson_low":lower,"wilson_high":upper})
    effect_rows=[]
    for a,b in EPISODES:
        for col in ("category","route","size"):
            p=data.loc[data["month"].isin([a,b]) & data["delivered_late"].notna()]
            wide=p.groupby(["month",col])["delivered_late"].agg(["count","sum"])
            old,now=wide.loc[a],wide.loc[b]
            old_n,new_n=int(old["count"].sum()),int(now["count"].sum())
            for group in sorted(set(old.index)|set(now.index)):
                n0,e0=old.loc[group] if group in old.index else (0,0)
                n1,e1=now.loc[group] if group in now.index else (0,0)
                r0=e0/n0 if n0 else e1/n1
                r1=e1/n1 if n1 else e0/n0
                p0,p1=n0/old_n,n1/new_n
                effect_rows.append({"before":a,"after":b,"dimension":col,"group":group,
                                    "prior_n":int(n0),"now_n":int(n1),"prior_events":int(e0),"now_events":int(e1),
                                    "mix_pp":100*(p1-p0)*(r0+r1)/2,
                                    "within_pp":100*(r1-r0)*(p0+p1)/2,
                                    "net_pp":100*(p1*r1-p0*r0)})
    return data,by,pooled,effect_rows


def textiles(history, items, delivery):
    selected=items.loc[items["category"].eq("cama_mesa_banho")].merge(
        history[["seller_id","order_id","purchased_at"]],on=["seller_id","order_id"],validate="many_to_one")
    selected=selected.loc[selected["purchased_at"].dt.month.between(2,7) & selected["purchased_at"].dt.year.isin([2017,2018])].copy()
    selected["year"]=selected["purchased_at"].dt.year
    years={year:set(rows["seller_id"]) for year,rows in selected.groupby("year")}
    output=[]
    for label,merchants in (("both",years[2017]&years[2018]),("2018_only",years[2018]-years[2017]),("2017_only",years[2017]-years[2018])):
        for year in (2017,2018):
            lines=selected.loc[selected["seller_id"].isin(merchants) & selected["year"].eq(year)]
            sold=delivery.loc[delivery["is_single_seller"].eq(1) & delivery["category"].eq("cama_mesa_banho")
                              & delivery["order_id"].isin(lines["order_id"])]
            output.append({"cohort":label,"year":year,"cohort_sellers":len(merchants),
                           "active_sellers":lines["seller_id"].nunique(),"trade_orders":lines["order_id"].nunique(),
                           "gmv":brl(lines["gmv_cents"].sum()),"review_n":int(sold["review_score"].count()),
                           "low_review_events":int(sold["low_review"].sum()),
                           "low_review_rate":ratio(sold["low_review"].sum(),sold["review_score"].count())})
    return output
