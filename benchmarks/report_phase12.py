"""Summarize censored runs separately; retain all 19 metrics and raw evidence."""

from collections import Counter,defaultdict
import json
from pathlib import Path
import re
import statistics as st

from .phase12 import OUTPUT,write


METRICS={
    "civilization_score":("points","A9 civilization score through the observed simulation minute; final comparisons require the requested horizon."),
    "population_survival_rate":("fraction","1 - deaths / population ever admitted; one if no population was admitted."),
    "resources_delivered":("resource_units_by_type","Accepted mission cargo at destination, including useful late deliveries; overflow excluded."),
    "resource_shortages":("resource_units_by_type","Integrated unmet consumption, with changing population/rates accounted for."),
    "resource_waste":("resource_units_by_type","Production/storage overflow and rejected destination overflow; destruction losses are separate."),
    "completed_missions":("missions","Whole missions completed by deadline, including generated proactive requests."),
    "failed_missions":("missions","Failed/expired revealed missions, including generated requests; pending missions are not automatically failed early."),
    "distance_travelled":("distance_units","Actual travelled distance including partial active legs."),
    "fuel_consumed":("fuel_units","Fuel burned on actual edge entry; refueling is a transfer, not consumption."),
    "transportation_cost":("credits","Operating credits during travel/repair pauses plus burned fuel times fixed fuel price."),
    "total_risk":("risk_ship_minutes","Route risk integrated over occupied ship-minutes, including in-transit pauses."),
    "graph_nodes_explored":("expansions","Forward route, lower-bound preprocessing and allocation/flow expansions; repeat visits count again."),
    "candidate_solutions_evaluated":("candidates","Planner-reported routing/scheduling/portfolio/evaluation candidates; see component work counters."),
    "states_explored":("states","Implementation state counter: route labels, flow expansions and charged DP table cells where applicable; interrupted component counters can omit unfinished work."),
    "search_space_reduction_percent":("percent","100*(1-pruned/unpruned charged states), only for a completed paired same-observation search with equal other limits; otherwise null."),
    "dynamic_events_handled":("external_events","Revealed professor events applied; excludes internal wakeups/completions/recoveries."),
    "average_replanning_seconds":("seconds_per_call","Mean planner plus repair/validation time over completed event-batch planning calls."),
    "execution_seconds":("seconds_process_inclusive","Harness elapsed time from launching the CLI through its exit: startup, input, simulation, validation, output, metadata and console included."),
    "peak_memory_bytes":("sampled_tree_resident_bytes","Maximum supervisor sample of CLI parent plus worker tree RSS; excludes the experiment driver and may miss transient peaks. Worker lifetime RSS and job commitment retained separately."),
}


def progress(row):
    """Recover the Phase 11 annotation defect without altering archived output."""
    if row["status"]=="completed": return row["horizon"],"completed simulation"
    for message in row["diagnostics"]:
        match=re.search(r"(?:score covers only minute |checkpoint through minute )(\d+)",message)
        if match: return int(match[1]),"explicit partial-result diagnostic"
    return row.get("observed_time"),"runtime_statistics"


def normalize(row):
    result=dict(row)
    observed,origin=progress(row)
    result.update(observed_time=observed,observed_time_source=origin)
    result["attempt_status"]=row.get("attempt_status","error" if row["exit_code"] not in (0,3) else row["status"])
    # Preserve raw envelopes, but use the declared Phase 12 units consistently;
    # historical states counters were mislabeled as candidates.
    metrics={k:dict(row["statistics"][k],unit=METRICS[k][0]) for k in METRICS}
    metrics["execution_seconds"]=dict(value=row["process_seconds"],unit=METRICS["execution_seconds"][0],reason="")
    peak=row["control"].get("sampled_peak_tree_resident_bytes")
    metrics["peak_memory_bytes"]=dict(value=peak,unit=METRICS["peak_memory_bytes"][0],
        reason="" if peak is not None else "supervisor did not publish memory measurements")
    result["reported_statistics"]=metrics
    result["complete_horizon"]=(row["status"]=="completed" and row["exit_code"]==0 and observed==row["horizon"])
    result["inclusive_time_budget_met"]=row["process_seconds"]<=row.get("run_seconds",float("inf"))
    result["budget_target_met"]=(result["complete_horizon"] and result["inclusive_time_budget_met"]
                                 and row["control"].get("time_budget_met") is True
                                 and row["control"].get("sampled_resident_budget_met") is True)
    return result


def spread(values):
    values=[v for v in values if v is not None]
    return None if not values else dict(n=len(values),mean=st.mean(values),median=st.median(values),
        minimum=min(values),maximum=max(values),stdev=st.stdev(values) if len(values)>1 else None)


def summarize(rows):
    groups=defaultdict(list)
    for row in rows: groups[row["group"],row["case"],row["policy"],row["revision"]].append(row)
    result=[]
    for (group,case,policy,revision),items in sorted(groups.items()):
        completed=[r for r in items if r["complete_horizon"]]
        result.append(dict(group=group,case=case,policy=policy,revision=revision,n=len(items),
            planning_seconds=sorted({r.get("planning_seconds") for r in items if r.get("planning_seconds") is not None}),
            completed=len(completed),budget_met=sum(r["budget_target_met"] for r in items),
            score=spread(r["statistics"]["civilization_score"]["value"] for r in completed),
            elapsed=spread(r["process_seconds"] for r in items),
            cli_elapsed=spread(r["control"].get("elapsed_seconds") for r in items),
            peak_mib=spread(None if r["control"].get("sampled_peak_tree_resident_bytes") is None else
                            r["control"]["sampled_peak_tree_resident_bytes"]/2**20 for r in items),
            observed=spread(r["observed_time"] for r in items),
            states=spread(r["statistics"]["states_explored"]["value"] for r in completed),
            stops=sum(r["counters"]["control_statistics"].get("budget_stops",0) for r in items),
            reasons=dict(Counter(r.get("failure_reason") or r["control"].get("reason") or
                ("CLI error; see retained stderr.txt" if r["attempt_status"]=="error" else "cooperative stop or completed") for r in items)),
            all_19={k:spread(r["reported_statistics"][k]["value"] for r in completed)
                    for k in METRICS if k not in ("resources_delivered","resource_shortages","resource_waste")},
            resource_vectors={k:{resource:spread(r["statistics"][k]["value"].get(resource,0) for r in completed)
                for resource in sorted({resource for r in completed for resource in r["statistics"][k]["value"]})}
                for k in ("resources_delivered","resource_shortages","resource_waste")}))
    return result


def paired_pruning(components):
    pairs=[]
    for p in components:
        if p["kind"]!="pruning" or p["policy"]!="pruned": continue
        q=next(r for r in components if r["kind"]=="pruning" and r["policy"]=="unpruned" and r["repeat"]==p["repeat"])
        valid=p["complete"] and q["complete"] and p["specification"]==q["specification"] and q["states"]>0
        pairs.append(dict(repeat=p["repeat"],pruned_states=p["states"],unpruned_states=q["states"],
            reduction_percent=100*(1-p["states"]/q["states"]) if valid else None,
            pruned_value=p["value"],unpruned_value=q["value"],
            reason="completed equal-observation bounded searches" if valid else "incomplete or incomparable"))
    return pairs


def main():
    rows=[normalize(json.loads(path.read_text(encoding="utf-8")))
          for group in ("scales","adversarial","defaults") for path in sorted((OUTPUT/group).glob("*/record.json"))]
    components=json.loads((OUTPUT/"components.json").read_text())["rows"] if (OUTPUT/"components.json").exists() else []
    archived=[normalize(json.loads(path.read_text(encoding="utf-8")))
              for path in sorted((OUTPUT/"archive").rglob("record.json"))]
    comparisons=[]
    for row in components:
        if row["kind"]=="pruning": continue
        name="subsets" if row["kind"]=="knapsack" else "exact"
        exact=next(r for r in components if (r["kind"],r["instance"],r["repeat"],r["policy"])==
                   (row["kind"],row["instance"],row["repeat"],name))
        comparisons.append(dict(kind=row["kind"],instance=row["instance"],repeat=row["repeat"],policy=row["policy"],
            ratio=row["value"]/exact["value"] if exact["complete"] and exact["value"] else None,
            gap=exact["value"]-row["value"] if exact["complete"] else None))
    data=dict(metric_definitions={k:dict(unit=v[0],definition=v[1]) for k,v in METRICS.items()},
        groups=summarize(rows),archived_groups=summarize(archived),archived_attempts=archived,
        pruning=paired_pruning(components),exact_comparisons=comparisons,rows=rows)
    write(OUTPUT/"summary.json",data)
    for g in data["groups"]:
        score="unavailable" if g["score"] is None else f"{g['score']['median']:.3f}"
        print(f"{g['group']:11} {g['case']:12} {g['policy']:10} {g['revision']:9} {g['completed']}/{g['n']} score={score:11} median_s={g['elapsed']['median']:.3f}")


if __name__=="__main__": main()
