"""Optional report figure; requires matplotlib, never used by the optimizer."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",nargs="?",default="benchmarks/phase10-results.json")
    parser.add_argument("--output",default="benchmarks/phase10-comparison.svg")
    args = parser.parse_args()
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))["rows"]
    grouped = defaultdict(list)
    for row in data: grouped[row["case"],row["policy"]].append(row)
    cases = list(dict.fromkeys(row["case"] for row in data))
    fig, axes = plt.subplots(2,2,figsize=(12,8),layout="constrained")
    colors = {"baseline":"#666666","pipeline":"#1665a7","hybrid":"#b45309"}
    for policy in colors:
        for axis,key,scale in ((axes[0,0],"score",1),(axes[0,1],"seconds",1000),(axes[1,0],"peak_bytes",1/2**20)):
            axis.plot(cases,[scale*median(r[key] for r in grouped[c,policy]) for c in cases],
                      marker="o",label=policy,color=colors[policy],linewidth=1.6)
            axis.tick_params(axis="x",rotation=30)
            axis.grid(axis="y",alpha=.2)
    axes[0,0].set_title("Realized simulator score (median of 3)")
    axes[0,1].set_title("Setup, simulation and result serialization (ms)")
    axes[0,1].set_yscale("log")
    axes[1,0].set_title("Fresh-process peak resident memory (MiB)")
    axes[0,0].legend(frameon=False)
    for case,color in (("construction","#1665a7"),("donors","#b45309")):
        row = grouped[case,"hybrid"][0]
        trace = [t for t in row["trace"] if t["call"] == 1]
        axes[1,1].step([t["elapsed"]*1000 for t in trace],[t["score"] for t in trace],
                       where="post",label=case,color=color)
    axes[1,1].set_title("Nominal incumbent convergence: first observation")
    axes[1,1].set_xlabel("Planning time (ms), repetition 0")
    axes[1,1].set_ylabel("Estimated horizon score")
    axes[1,1].legend(frameon=False)
    axes[1,1].grid(alpha=.2)
    fig.suptitle("Phase 10 local comparisons — quality gains incur search overhead",fontsize=14)
    fig.savefig(args.output)
    plt.close(fig)


if __name__ == "__main__": main()
