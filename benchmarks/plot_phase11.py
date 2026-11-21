"""Optional measured comparison chart; matplotlib is not a solver dependency."""

import argparse
import json
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",nargs="?",default="benchmarks/phase11-results.json")
    parser.add_argument("--output",default="benchmarks/phase11-comparison.svg")
    args=parser.parse_args()
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    data=json.loads(Path(args.input).read_text(encoding="utf-8"))
    rows={(r["case"],r["policy"]):r for r in data["summaries"]}
    cases=("route","fleet","construction","disruptions")
    colors={"nominal_greedy":"#666666","aware_fast":"#8b5cf6","aware_greedy":"#1672b6",
            "aware_hybrid":"#b45309","adaptive":"#127b5c"}
    fig,axes=plt.subplots(2,2,figsize=(12,8),layout="constrained")
    for policy,color in colors.items():
        values=[rows[c,policy] for c in cases]
        axes[0,0].plot(cases,[r["mean_score"] for r in values],marker="o",label=policy,color=color)
        for ax,key in ((axes[0,1],"median_ms"),(axes[1,0],"peak_mib"),(axes[1,1],"median_states")):
            ax.plot(cases,[r[key] for r in values],marker="o",color=color)
    for ax,title in zip(axes.flat,("Mean realized score (8 outcome seeds)","Median worker inclusive time (ms)",
                                   "Maximum fresh-worker peak RSS (MiB)","Median explored search states")):
        ax.set_title(title); ax.grid(axis="y",alpha=.2)
    axes[0,0].legend(frameon=False,fontsize=9)
    axes[0,1].set_yscale("log")
    fig.suptitle("Phase 11: adaptive control and reliability have case-dependent tradeoffs",fontsize=14)
    fig.savefig(args.output); plt.close(fig)


if __name__=="__main__": main()
