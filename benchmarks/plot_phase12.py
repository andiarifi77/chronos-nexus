"""Optional scientific figures from retained Phase 12 raw measurements."""

import json
from statistics import median

from .phase12 import OUTPUT


def main():
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    data=json.loads((OUTPUT/"summary.json").read_text())
    groups={(g["group"],g["case"],g["policy"],g["revision"]):g for g in data["groups"]}
    cases=("small","medium","large","extreme")
    fig,axes=plt.subplots(1,2,figsize=(12,4.5),layout="constrained")
    for series,(policy,revision,color,label) in enumerate((("adaptive","reference","#777777","Adaptive, Phase 11"),
        ("seed","optimized","#1665a7","Timed greedy baseline"),("adaptive","optimized","#b45309","Adaptive, optimized"))):
        rows=[groups.get(("scales",case,policy,revision)) for case in cases]
        positions=[i+(series-1)*.25 for i in range(len(cases))]
        values=[r["elapsed"]["median"] if r else float("nan") for r in rows]
        errors=[[r["elapsed"]["median"]-r["elapsed"]["minimum"] if r else 0 for r in rows],
                [r["elapsed"]["maximum"]-r["elapsed"]["median"] if r else 0 for r in rows]]
        axes[0].bar(positions,values,width=.23,color=color,label=label,yerr=errors,capsize=2)
        axes[1].plot(cases,[r["peak_mib"]["maximum"] if r and r["peak_mib"] else None for r in rows],marker="o",color=color)
        for i,r in enumerate(rows):
            if r: axes[0].annotate(f"{r['completed']}/{r['n']}",(positions[i],r["elapsed"]["maximum"]),
                xytext=(0,4),textcoords="offset points",ha="center",fontsize=8)
    axes[0].set_xticks(range(len(cases)),cases)
    axes[0].set_ylim(0,44)
    axes[0].set_title("Median attempt duration; labels = full-horizon runs")
    axes[0].set_ylabel("Seconds including CLI startup and output")
    axes[0].legend(frameon=False,fontsize=8,loc="upper left")
    axes[1].set_title("Maximum sampled CLI + worker RSS")
    axes[1].set_ylabel("MiB")
    axes[1].axhline(512,color="#aaaaaa",linestyle="--",label="512 MiB declared ceiling")
    for ax in axes: ax.grid(axis="y",alpha=.2)
    fig.suptitle("Four professor scales: early failure is not faster solution",fontsize=14)
    for extension in ("svg","png"): fig.savefig(OUTPUT/("scale-comparison."+extension))
    plt.close(fig)

    fig,axes=plt.subplots(2,2,figsize=(12,8),layout="constrained")
    cases=("construction","shortage","bottleneck","uncertain","events")
    for policy,color in (("seed","#777777"),("greedy","#1665a7"),("hybrid","#b45309"),("adaptive","#127b5c"),("fixed","#8b5cf6")):
        rows=[groups.get(("adversarial",c,policy,"optimized")) for c in cases]
        for ax,field,stat in ((axes[0,0],"score","mean"),(axes[0,1],"elapsed","median"),(axes[1,0],"states","median")):
            ax.plot(cases,[r[field][stat] if r and r[field] else None for r in rows],marker="o",label=policy,color=color)
            ax.tick_params(axis="x",rotation=20)
    axes[0,0].set_title("Mean realized final score (completed runs only)")
    axes[0,0].legend(frameon=False,ncol=2,fontsize=9)
    axes[0,1].set_title("Median inclusive command seconds")
    axes[1,0].set_title("Median reported search-state counter")
    axes[1,0].set_yscale("symlog",linthresh=1)
    for row in data["rows"]:
        if (row["group"],row["case"],row["policy"])!=("adversarial","construction","hybrid"): continue
        trace=[r for r in row["hybrid_trace"] if r["call"]==1]
        axes[1,1].step([r["elapsed"]*1000 for r in trace],[r["score"] for r in trace],where="post",label=f"seed {row['outcome_seed']}")
    axes[1,1].set_title("Hybrid incumbent convergence: construction, call 1")
    axes[1,1].set_xlabel("Planning milliseconds"); axes[1,1].set_ylabel("Nominal horizon score")
    axes[1,1].legend(frameon=False,fontsize=9)
    for ax in axes.flat: ax.grid(axis="y",alpha=.2)
    fig.suptitle("Adversarial mechanisms and bounded hybrid behavior",fontsize=14)
    for extension in ("svg","png"): fig.savefig(OUTPUT/("method-comparison."+extension))
    plt.close(fig)

    fig,axes=plt.subplots(1,2,figsize=(11,4.5),layout="constrained")
    for kind,ax,policies in (("knapsack",axes[0],("greedy","improved","dp")),("schedule",axes[1],("greedy","improved","hybrid"))):
        for policy in policies:
            rows=[r for r in data["exact_comparisons"] if r["kind"]==kind and r["policy"]==policy]
            cases=sorted({r["instance"] for r in rows})
            ax.plot(cases,[median(r["ratio"] for r in rows if r["instance"]==i and r["ratio"] is not None) for i in cases],
                marker="o",label=policy)
        ax.set_title("Independent integer knapsack" if kind=="knapsack" else "Static tiny scheduling")
        ax.set_xlabel("Instance"); ax.set_ylabel("Objective / completed exhaustive optimum")
        ax.set_xticks(cases); ax.legend(frameon=False); ax.grid(alpha=.2); ax.set_ylim(0,1.05)
    fig.suptitle("Restricted exact references; no integrated optimality claim",fontsize=14)
    for extension in ("svg","png"): fig.savefig(OUTPUT/("exact-comparison."+extension))
    plt.close(fig)


if __name__=="__main__": main()
