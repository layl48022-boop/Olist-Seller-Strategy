"""Render editorial figures from the published, aggregated Olist inputs."""

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager, ticker
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
D = json.loads((ROOT / "docs/assets/figure-data.json").read_text(encoding="utf-8"))
OUT = ROOT / "docs/assets/figures"
BLUE, TEAL, RUST, LIGHT, INK = "#34577b", "#357773", "#a1533c", "#b9c5cf", "#1c2b36"


def config(font):
    if font:
        font_manager.fontManager.addfont(font)
        families = [font_manager.FontProperties(fname=font).get_name()]
    else:
        families = ["Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC", "SimHei"]
    plt.rcParams.update({
        "font.family": families + ["DejaVu Sans"], "axes.unicode_minus": False,
        "text.color": INK, "axes.labelcolor": INK, "axes.spines.top": False,
        "axes.spines.right": False, "axes.spines.left": False, "axes.spines.bottom": False,
        "grid.color": "#dfe6ea", "grid.linewidth": .65, "axes.axisbelow": True,
        "font.size": 12, "xtick.color": "#4b5d68", "ytick.color": "#4b5d68",
    })


def make(w=9.2, h=4.3):
    fig, ax = plt.subplots(figsize=(w,h), layout="constrained")
    ax.grid(axis="y")
    ax.tick_params(length=0, pad=8)
    return fig, ax


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT/name, dpi=150, facecolor="white")
    plt.close(fig)


def waterfall(ax, labels, first, steps, last, ylabel="万 BRL"):
    values = [first, *steps, last]
    totals = np.r_[first, first+np.cumsum(steps)]
    lows = [0, *[min(a,b) for a,b in zip(totals[:-1],totals[1:])], 0]
    colors = [BLUE, *[TEAL if x>=0 else RUST for x in steps], BLUE]
    ax.bar(range(len(values)), np.abs(values), bottom=lows, color=colors, width=.62)
    for i, value in enumerate(values):
        top = lows[i]+abs(value)
        label = f"{value:,.2f}" if i in (0,len(values)-1) else f"{value:+,.2f}"
        ax.annotate(label, (i,top), xytext=(0,8), textcoords="offset points", ha="center", fontweight="bold")
    for i, total in enumerate(totals):
        ax.hlines(total, i+.31, i+.69, colors="#8998a3", linestyles="dotted")
    ax.set(xticks=range(len(values)), xticklabels=labels, ylabel=ylabel, ylim=(0,max(totals)*1.18))


def render():
    trend = D["trend"]
    labels = [r["purchase_month"][:7] for r in trend]
    fig, axes = plt.subplots(2, 1, sharex=True, figsize=(9.2,5.0), layout="constrained")
    for ax, key, label, scale, color in zip(axes, ("gmv","valid_order_count"), ("商品 GMV（万 BRL）","有效订单（笔）"), (10000,1), (BLUE,TEAL),strict=True):
        ys=[float(r[key])/scale for r in trend]
        ax.plot(range(len(ys)),ys,marker="o",markersize=3,color=color)
        ax.grid(axis="y")
        ax.tick_params(length=0,pad=7)
        ax.set_ylabel(label)
        for date, offset in (("2017-11",(0,10)),("2018-06",(0,-19))):
            i=labels.index(date)
            ax.scatter(i,ys[i],color=RUST,zorder=3)
            ax.annotate(f"{ys[i]:,.1f}" if scale==10000 else f"{ys[i]:,.0f}",(i,ys[i]),xytext=offset,textcoords="offset points",ha="center",color=RUST)
        ax.margins(y=.23)
    ticks = sorted({0,3,6,9,12,15,17})
    axes[-1].set_xticks(ticks,[labels[t] for t in ticks])
    save(fig,"01-gmv-trend.png")

    row=D["endpoint"]
    fig,ax=make(h=4.15)
    waterfall(ax,["2017-02","订单量变化","客单价变化","2018-07"],float(row["prior_gmv"])/1e4,
              [float(row[k])/1e4 for k in ("order_scale","order_aov")],float(row["gmv"])/1e4)
    save(fig,"02-growth-bridge.png")

    row=D["june"]
    fig,axes=plt.subplots(2,1,figsize=(9.2,6.35),layout="constrained",gridspec_kw={"height_ratios":[1.38,1]})
    for ax in axes: ax.tick_params(length=0,pad=7)
    axes[0].grid(axis="y")
    waterfall(axes[0],["2018-05","订单量减少","客单价下降","2018-06"],float(row["prior_gmv"])/1e4,
              [float(row[k])/1e4 for k in ("order_scale","order_aov")],float(row["gmv"])/1e4)
    axes[0].set_title("订单量与客单价拆解",loc="left",fontsize=13)
    ax=axes[1]
    groups={r["seller_group"]:r for r in D["june_groups"]}
    keys=("both","current_only","prior_only")
    y=np.arange(3)
    vals=[float(groups[k]["delta_gmv"])/1e4 for k in keys]
    ax.barh(y,vals,color=[RUST,TEAL,RUST],height=.54)
    ax.axvline(0,color="#8a98a0",lw=.8)
    ax.set_yticks(y,["两月均成交","仅 6 月成交","仅 5 月成交"])
    ax.invert_yaxis()
    ax.set(xlim=(-17.5,17.5),xlabel="对 6 月 GMV 变化的贡献（万 BRL）")
    for yy,v in zip(y,vals,strict=True): ax.text(v+(0.45 if v>0 else -.45),yy,f"{v:+.2f}",va="center",ha="left" if v>0 else "right")
    ax.set_title("按是否在两个月成交拆解",loc="left",fontsize=13)
    save(fig,"03-june-diagnosis.png")

    fig,ax=make(h=4.55)
    for r in D["category"]:
        name=r["category_en"]
        x,y=float(r["gmv"])/1e4,float(r["growth_rate"])
        highlighted={"watches_gifts":"腕表礼品","health_beauty":"美妆健康"}
        ax.scatter(x,y,color=TEAL if name in highlighted else LIGHT,s=66 if name in highlighted else 27)
        if name in highlighted:
            offset=(0,9) if name=="watches_gifts" else (0,-18)
            ax.annotate(highlighted[name],(x,y),xytext=offset,textcoords="offset points",ha="center")
    cut=D["category_cutoffs"]
    ax.axhline(float(cut["growth_threshold"]),color="#8a98a0",ls="--",lw=.9)
    ax.axvline(float(cut["size_threshold"])/1e4,color="#8a98a0",ls="--",lw=.9)
    ax.set(xlabel="2018 年 2–7 月商品 GMV（万 BRL）",ylabel="对比 2017 年同期的 GMV 变化率")
    ax.yaxis.set_major_formatter(ticker.PercentFormatter(1))
    save(fig,"04-categories.png")

    fig,ax=make(h=3.5)
    ax.grid(False)
    ax.grid(axis="x")
    for i,r in enumerate(D["routes"]):
        pre,post,total=[float(r[k]) for k in ("pre_mean","post_mean","total_mean")]
        ax.barh(i,pre,color=LIGHT,height=.50,label="下单至交运" if i==0 else None)
        ax.barh(i,post,left=pre,color=TEAL,height=.50,label="交运至签收" if i==0 else None)
        ax.text(pre/2,i,f"{pre:.2f}",ha="center",va="center")
        ax.text(pre+post/2,i,f"{post:.2f}",ha="center",va="center",color="white")
        ax.text(total+.3,i,f"{total:.2f} 天",va="center")
    ax.set(yticks=[0,1],yticklabels=["州内","跨州"],xlim=(0,19),xlabel="平均用时（天）")
    ax.invert_yaxis()
    ax.legend(loc="upper center",bbox_to_anchor=(.5,1.20),ncol=2,frameon=False)
    save(fig,"05-delivery.png")

    fig,ax=make(h=4.1)
    rows=D["cohort"]
    days=[r["days"] for r in rows]
    for key,label,c,offset in [("repeat","窗口内曾再次成交",BLUE,9),("active","窗口末 30 天仍成交",TEAL,-18)]:
        vals=[r[key]/r["eligible"] for r in rows]
        ax.plot(days,vals,color=c,marker="o",label=label)
        for x,v in zip(days,vals,strict=True): ax.annotate(f"{v:.1%}",(x,v),xytext=(0,offset),textcoords="offset points",ha="center")
    ax.set(xticks=days, xticklabels=[f"{r['days']} 天\n样本 {r['eligible']:,} 家" for r in rows], ylim=(.39,.89))
    ax.yaxis.set_major_formatter(ticker.PercentFormatter(1))
    ax.legend(loc="upper left",frameon=False)
    save(fig,"06-seller-continuity.png")

    fig,ax=make(h=4.6)
    ax.grid(False)
    ax.grid(axis="x")
    y=np.arange(5)
    labels=["核心维护","重点治理","低成本扶持","标准诊断","质量待确认"]
    for key,label,offset,c in [("seller_share","商家数占比",-.16,LIGHT),("gmv_share","近 90 日商品 GMV 占比",.16,TEAL)]:
        vals=[float(r[key]) for r in D["layers"]]
        ax.barh(y+offset,vals,height=.27,color=c,label=label)
        for i,v in enumerate(vals): ax.text(v+.013,i+offset,f"{v:.1%}",va="center",fontsize=11)
    ax.set(yticks=y,yticklabels=labels,xlim=(0,1))
    ax.invert_yaxis()
    ax.xaxis.set_major_formatter(ticker.PercentFormatter(1))
    ax.legend(loc="upper right",frameon=False)
    save(fig,"07-seller-tiers.png")

    fig,ax=make(h=4.7)
    for method,label,c,style in [
        ("historical_late_orders","按历史迟交订单数",TEAL,"-"),("historical_gmv","按历史 GMV",BLUE,"-"),
        ("random","随机分配（200 次均值）","#71818c","--")]:
        rows=sorted([r for r in D["budget"] if r["method"]==method],key=lambda r:float(r["selected_sellers"]))
        k=[float(r["selected_sellers"]) for r in rows]
        vals=[float(r["future_late_orders"]) for r in rows]
        ax.plot(k,vals,marker="o",color=c,ls=style,label=label)
        if method!="random":
            for index,y in enumerate(vals[:3]):
                ax.annotate(f"{y:.0f}",(k[index],y),xytext=(0,9 if method=="historical_late_orders" else -17),textcoords="offset points",ha="center",color=c)
    ax.set(xlabel="可用名额（家）",ylabel="名单覆盖的未来迟交订单（笔）",xticks=[10,20,30,50,100],ylim=(0,195))
    ax.legend(frameon=False,loc="upper left")
    save(fig,"08-capacity.png")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font",help="Optional CJK font file, e.g. a Microsoft YaHei or Noto Sans CJK font.")
    config(parser.parse_args().font)
    render()

