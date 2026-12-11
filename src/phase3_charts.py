"""Static, reproducible figures for the merchant diagnosis."""

import matplotlib
matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import PercentFormatter

from src.phase3_features import frame


BLUE, TEAL, GOLD, RED, GRAY = "#295BA7", "#187E78", "#D68C36", "#BC5061", "#66778B"
COLORS = {"A":TEAL,"B":RED,"C":BLUE,"D":GOLD,"U":GRAY}
MAIN = "Purchase dates Feb 2017–Jul 2018 unless noted."
ASOF = "Merchant snapshots at 1 May 2018. Trade and service use prior 90 days."


def chart(path,title,note,rows=1,cols=1,size=(9.3,5.1)):
    fig,axes=plt.subplots(rows,cols,squeeze=False,figsize=size)
    fig.suptitle(title,x=.055,ha="left",fontweight="bold",fontsize=15)
    fig.text(.055,.026,note,color=GRAY,fontsize=8)
    return fig,axes


def finish(fig,axes,path):
    for ax in axes.flat:
        ax.spines[["top","right"]].set_visible(False)
        ax.set_axisbelow(True)
        ax.grid(axis="y",alpha=.18)
    fig.tight_layout(rect=(.02,.07,.99,.93))
    fig.savefig(path,dpi=145,facecolor="white")
    plt.close(fig)


def render(tables,path,cfg):
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":9,"text.color":"#162637"})
    file=lambda name:path/name

    trends=frame(tables["cohort_by_month"])
    matrix=trends.pivot(index="cohort",columns="age_month",values="active_rate")
    fig,axes=chart(path,"Observed seller activity by first-trade cohort",
                   "Each cell uses sellers with a complete target month. Blank = outside the observation window.",size=(9.8,6.5))
    ax=axes[0,0]
    shown=ax.imshow(np.ma.masked_invalid(matrix.to_numpy()),vmin=0,vmax=1,
                    cmap="Blues",aspect="auto",interpolation="nearest")
    fig.colorbar(shown,ax=ax,label="Active share",format=PercentFormatter(1))
    ax.set_xticks(range(len(matrix.columns)),matrix.columns)
    ax.set_yticks(range(len(matrix.index)),matrix.index)
    ax.set_xlabel("Calendar months after first observed trade")
    ax.set_ylabel("First observed trade month")
    for i,r in enumerate(matrix.to_numpy()):
        for j,value in enumerate(r):
            if np.isfinite(value):
                ax.text(j,i,f"{value:.0%}",ha="center",va="center",fontsize=7,
                        color="white" if value>.64 else "#153250")
    finish(fig,axes,file("01_cohort_heatmap.png"))

    daily=frame(tables["cohort_by_day"]).groupby("days")[["eligible_sellers","repeat_sellers","interval_active_sellers"]].sum()
    fig,axes=chart(path,"Repeated trade and later activity",
                   "Complete follow-up only. Repeat excludes the first order. Each point has its own mature denominator.")
    ax=axes[0,0]
    for field,label,color in [("repeat_sellers","Repeated since first trade",BLUE),
                              ("interval_active_sellers","Active in last 30 days of follow-up",TEAL)]:
        ax.plot(daily.index,daily[field]/daily["eligible_sellers"],marker="o",label=label,color=color)
    ax.set_xticks(daily.index,[f"{d} days\nn={n:,}" for d,n in zip(daily.index,daily.eligible_sellers)])
    ax.yaxis.set_major_formatter(PercentFormatter(1))
    ax.legend(frameon=False)
    finish(fig,axes,file("02_seller_continuity.png"))

    productivity=frame(tables["seller_productivity_cohorts"])
    fig,axes=chart(path,"GMV changes by observed seller trading set",
                   "Comparisons use adjacent purchase months and the same Phase 2 GMV; sets do not imply entry or churn.")
    ax=axes[0,0]
    for idx,(key,label,color) in enumerate([("both","Both months",BLUE),("current_only","Current month only",TEAL),
                                         ("prior_only","Prior month only",RED)]):
        group=productivity[productivity["seller_group"]==key]
        ax.bar(np.arange(len(group))+(idx-1)*.23,group["delta_gmv"].astype(float)/1000,.21,label=label,color=color)
    ax.axhline(0,color=GRAY,lw=.8)
    ax.set_xticks([0,1],["May → Jun 2018","Jun → Jul 2018"])
    ax.set_ylabel("GMV contribution (BRL thousand)")
    ax.legend(frameon=False)
    finish(fig,axes,file("03_seller_productivity.png"))

    head=frame(tables["head_stability"])
    moves=frame(tables["head_rank_moves"])
    fig,axes=chart(path,"Top-seller stability and watches & gifts ranks",
                   "Each comparison uses 30 days per window; rank scatter includes watch sellers ranked in both periods.",1,2,(10.5,5.1))
    for name,rows in head.groupby("scope"):
        axes[0,0].plot(rows["anchor"].str[5:],rows["jaccard"],marker="o",label=name.replace("_"," "))
    axes[0,0].set_ylabel("Prior/current head-set Jaccard")
    axes[0,0].set_ylim(0,1)
    axes[0,0].legend(frameon=False)
    sub=moves.query("scope == 'watches_gifts' and anchor == '2018-08-01'").dropna(subset=["prior_rank","rank"])
    ceiling=max(sub["prior_rank"].max(),sub["rank"].max(),1)
    axes[0,1].scatter(sub["prior_rank"],sub["rank"],color=TEAL,alpha=.75)
    axes[0,1].plot([1,ceiling],[1,ceiling],color=GRAY,ls="--")
    axes[0,1].set_xlabel("Rank in 30 days to 1 July")
    axes[0,1].set_ylabel("Rank in 30 days to 1 August")
    finish(fig,axes,file("04_head_stability.png"))

    layers=frame(tables["seller_layers"])
    selected=layers[layers["as_of"].astype(str).eq(cfg["candidate_snapshot"])]
    fig,axes=chart(path,"Merchant value and service evidence",
                   ASOF+" U sits on a separate guide line for insufficient samples.")
    ax=axes[0,0]
    for tier,grp in selected.groupby("tier"):
        target=grp["risk_signal_score"].fillna(-.02)
        ax.scatter(grp["value_score"],target,s=11,alpha=.58,color=COLORS[tier],label=f"{tier} · {len(grp):,}")
    ax.axvline(selected["value_threshold"].iloc[0],ls="--",lw=.9,color=GRAY)
    ax.axhline(0,lw=.8,color=GRAY)
    ax.set_xlabel("Development-reference value percentile score")
    ax.set_ylabel("Weighted Wilson lower-bound excess")
    ax.legend(loc="upper left",ncol=3,frameon=False)
    finish(fig,axes,file("05_segmentation_matrix.png"))

    metrics=frame(tables["seller_layer_metrics"])
    metrics=metrics[metrics["as_of"].astype(str).eq(cfg["candidate_snapshot"])]
    fig,axes=chart(path,"Layer mix and observed service outcomes",
                   ASOF+" Service bars pool events and eligible orders; U remains an uncertain quality group.",1,2,(10.7,5.1))
    x=np.arange(len(metrics))
    a,b=axes[0]
    a.bar(x-.17,metrics["seller_share"],.31,color=BLUE,label="Seller share")
    a.bar(x+.17,metrics["gmv_share"],.31,color=TEAL,label="GMV share")
    b.bar(x-.25,metrics["handoff_rate"],.22,color=BLUE,label="Late handoff")
    b.bar(x,metrics["delivery_late_rate"],.22,color=GOLD,label="Late delivery")
    b.bar(x+.25,metrics["low_review_rate"],.22,color=RED,label="Low review")
    for ax in (a,b):
        ax.set_xticks(x,metrics["tier"])
        ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.legend(frameon=False)
    finish(fig,axes,file("06_layer_metrics.png"))

    sample=selected[selected["w90_handoff_n"].gt(0)]
    fig,axes=chart(path,"Why low-denominator late-handoff rates are unstable",
                   ASOF+" Points compare the observed rate and 95% Wilson lower bound on the same sellers.")
    ax=axes[0,0]
    ax.scatter(sample["w90_handoff_n"],sample["w90_handoff_rate"],s=12,color=GRAY,alpha=.3,label="Observed rate")
    ax.scatter(sample["w90_handoff_n"],sample["handoff_wilson_low"],s=10,color=TEAL,alpha=.56,label="Wilson lower bound")
    ax.axvline(cfg["quality"]["minimum_orders_each_signal"],ls="--",color=GRAY,lw=.8,label="Minimum samples")
    ax.set_xscale("log")
    ax.set_xlabel("Eligible single-seller handoffs (log scale)")
    ax.yaxis.set_major_formatter(PercentFormatter(1))
    ax.legend(frameon=False)
    finish(fig,axes,file("07_small_sample_quality.png"))

    operations=frame(tables["fulfillment_groups"])
    routes=operations.query("grouping == 'route' and key in ['within','cross']").set_index("key").loc[["within","cross"]]
    fig,axes=chart(path,"Where cross-state delivery takes longer",
                   MAIN+" Matched orders require all three chronological timestamps.")
    ax=axes[0,0]
    ax.bar([0,1],routes["pre_mean"],color=BLUE,label="Purchase to handoff")
    ax.bar([0,1],routes["post_mean"],bottom=routes["pre_mean"],color=TEAL,label="Handoff to receipt")
    ax.set_xticks([0,1],[f"{key.title()} state\nn={n:,}" for key,n in zip(routes.index,routes.triple_n)])
    ax.set_ylabel("Mean days, common valid samples")
    ax.legend(frameon=False)
    finish(fig,axes,file("08_route_nodes.png"))

    episodes=operations.query("grouping == 'monthly' and key in ['2017-10','2017-11','2018-02','2018-03']")
    fig,axes=chart(path,"Two fulfillment deterioration episodes",
                   "Delivered by purchase month. Segment means use matching timestamps; each rate uses its eligible sample.",1,2,(10.4,5.3))
    ax=axes[0,0]
    ax.bar(episodes["key"],episodes["pre_mean"],color=BLUE,label="Purchase to handoff")
    ax.bar(episodes["key"],episodes["post_mean"],bottom=episodes["pre_mean"],color=TEAL,label="Handoff to receipt")
    ax.set_ylabel("Mean days")
    ax.legend(frameon=False)
    ax=axes[0,1]
    ax.plot(episodes["key"],episodes["late_rate"],label="Late delivery (all)",color=RED,marker="o")
    ax.plot(episodes["key"],episodes["handoff_rate"],label="Late handoff (single seller)",color=BLUE,marker="o")
    ax.yaxis.set_major_formatter(PercentFormatter(1))
    ax.legend(frameon=False)
    finish(fig,axes,file("09_episode_quality.png"))

    associations=frame(tables["review_associations"])
    b=associations.query("grouping == 'deviation' and key != 'unknown'")
    order=["on_time","late_1_3","late_4_7","late_8_plus"]
    fig,axes=chart(path,"Delivery deviation and low ratings",
                   "95% Wilson intervals. Each timing variant chooses its own representative review per eligible order.")
    ax=axes[0,0]
    for idx,(name,label,color) in enumerate([("all","All valid reviews",BLUE),("at_or_after","At/after receipt",TEAL),("before","Before receipt",RED)]):
        rows=b.loc[b["variant"].eq(name)].set_index("key").reindex(order)
        y=rows["low_rate"]
        ax.errorbar(np.arange(4)+(idx-1)*.07,y,yerr=[(y-rows["wilson_low"]).clip(lower=0),(rows["wilson_high"]-y).clip(lower=0)],
                    fmt="o-",capsize=2,color=color,label=label)
    main=b.loc[b["variant"].eq("all")].set_index("key").reindex(order)
    ax.set_xticks(range(4),[f"{lab}\nn={int(n):,}" for lab,n in zip(["On/before","1–3 days","4–7 days","8+ days"],main["review_n"])])
    ax.yaxis.set_major_formatter(PercentFormatter(1))
    ax.set_ylabel("Low ratings among eligible reviews")
    ax.legend(frameon=False)
    finish(fig,axes,file("10_delivery_reviews.png"))

    candidates=frame(tables["risk_candidates"]).head(15)
    fig,axes=chart(path,"High-value high-risk candidates",
                   ASOF+" bars show the two conservative risk signals relative to frozen category or platform baselines.",
                   size=(9.5,6.3))
    ax=axes[0,0]
    handoff=(candidates["handoff_wilson_low"]-candidates["handoff_benchmark"]).clip(lower=0)
    review=(candidates["review_wilson_low"]-candidates["low_review_benchmark"]).clip(lower=0)
    y=np.arange(len(candidates))
    ax.barh(y-.16,handoff,.30,color=BLUE,label="Late handoff lower bound excess")
    ax.barh(y+.16,review,.30,color=RED,label="Low review lower bound excess")
    ax.set_yticks(y,[f"#{r.candidate_rank} {r.seller_id[:8]} · n={r.w90_handoff_n}/{r.w90_review_n}" for r in candidates.itertuples()])
    ax.invert_yaxis()
    ax.xaxis.set_major_formatter(PercentFormatter(1))
    ax.legend(frameon=False)
    finish(fig,axes,file("11_risk_candidates.png"))
