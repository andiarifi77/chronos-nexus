"""Paired uncertainty/controller experiments; not the Phase 12 scale study.

Each row is a fresh process with the same exogenous tape and keyed traversal
outcome seed as its paired policies. No evaluation seed enters observations.
"""

import argparse
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from random import Random
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from chronos_nexus.allocation import AllocationPolicy
from chronos_nexus.control import AdaptivePlanner, ControlPolicy
from chronos_nexus.io import dumps, loads, to_data
from chronos_nexus.models import Event
from chronos_nexus.output import Result
from chronos_nexus.runtime import RunGuard
from chronos_nexus.simulation import Simulator
from chronos_nexus.simulation_metrics import peak_memory_bytes
from tests.test_hybrid import conflict
from tests.test_scheduling import FleetTests
from tests.test_uncertainty import alternatives, VARIABLE
from benchmarks.phase10 import scenario as phase10_scenario


POLICIES=("nominal_greedy","aware_fast","aware_greedy","aware_hybrid","adaptive")
CASES=("route","fleet","construction","disruptions")


def scenario(case,event_seed):
    if case=="route": return alternatives()
    if case=="fleet":
        s=FleetTests().scenario()
        return replace(s,spacecraft=tuple(replace(x,reliability=.9) for x in s.spacecraft),
            routes=tuple(replace(e,reliability=.95,travel_distribution=VARIABLE) for e in s.routes),
            missions=tuple(replace(m,deadline=3) for m in s.missions))
    if case=="construction":
        s=conflict()
        return replace(s,routes=tuple(replace(e,reliability=.98) for e in s.routes))
    s=phase10_scenario("mixed2",seed=1101)
    rng=Random(event_seed)
    events=tuple(replace(e,recovery_time=rng.randrange(5,10)) if e.kind=="route_unavailable" else e for e in s.events)
    return replace(s,routes=tuple(replace(e,reliability=.92,travel_distribution=VARIABLE) for e in s.routes),
                   spacecraft=tuple(replace(x,reliability=.95) for x in s.spacecraft),events=events)


def worker(case,policy,repeat,planning_seconds=.5):
    start=perf_counter()
    event_seed,outcome_seed,planner_seed=1700+repeat,11000+repeat,2300+repeat
    s=scenario(case,event_seed)
    s=replace(s,configuration=replace(s.configuration,budget=replace(s.configuration.budget,
                  planning_seconds=planning_seconds,run_seconds=30)))
    initial_hash=sha256(dumps(replace(s,events=())).encode()).hexdigest()
    events_hash=sha256(json.dumps(to_data(s.events),sort_keys=True).encode()).hexdigest()
    encoded=dumps(s); s=loads(encoded)  # same validated input load in every arm
    setup=perf_counter()-start
    mode="adaptive" if policy=="adaptive" else "fixed"
    fixed="greedy" if policy=="adaptive" else policy.split("_")[1]
    p=AdaptivePlanner(policy=ControlPolicy(mode=mode,fixed_algorithm=fixed,uncertainty=policy!="nominal_greedy"),
        allocation_policy=AllocationPolicy(horizon=30,reserve_minutes=0),planner_seed=planner_seed)
    sim=Simulator(s,outcome_seed=outcome_seed)
    result=sim.run(p,control=RunGuard(30,512*2**20,start=start))
    assert loads(dumps(result),Result)==result
    sim.assert_conservation(); sim.repair.index.assert_consistent()
    elapsed=perf_counter()-start
    # Private counters are inspected only AFTER all planning/execution ends.
    # They identify common keyed trials, never a planner feature or score input.
    traversals={f"{ship}/{edge}":count for (ship,edge),count in sim._outcomes._visits.items()}
    return dict(case=case,policy=policy,repeat=repeat,event_seed=event_seed,outcome_seed=outcome_seed,
        planner_seed=planner_seed,world_seed=1101,initial_hash=initial_hash,events_hash=events_hash,
        score=result.civilization_score,completed=result.statistics["completed_missions"].value,
        failed=result.statistics["failed_missions"].value,status=result.status,rejected=len(sim.rejected_plans),
        seconds=elapsed,setup_seconds=setup,peak_bytes=peak_memory_bytes(),
        states=result.statistics["states_explored"].value,control=p.control_statistics,
        uncertainty=result.uncertainty_statistics,traversals=traversals,
        trace=[dict(time=t.time,algorithm=t.algorithm,estimated_quality=t.estimated_quality,
                    elapsed=t.elapsed_seconds,work=t.work) for t in result.control_trace])


def report(rows,planning_seconds):
    summaries=[]
    for case in sorted({r["case"] for r in rows}):
        for policy in POLICIES:
            group=[r for r in rows if r["case"]==case and r["policy"]==policy]
            if not group: continue
            scores=[r["score"] for r in group]
            summaries.append(dict(case=case,policy=policy,n=len(group),mean_score=statistics.mean(scores),
                min_score=min(scores),max_score=max(scores),mean_completed=statistics.mean(r["completed"] for r in group),
                median_ms=1000*statistics.median(r["seconds"] for r in group),
                median_process_ms=1000*statistics.median(r["process_seconds"] for r in group),
                peak_mib=max(r["peak_bytes"] for r in group)/2**20,
                median_states=statistics.median(r["states"] for r in group),
                stops=sum(r["control"].get("budget_stops",0) for r in group),
                choices=dict(sum((Counter({k:v for k,v in r["control"].items() if k.startswith("selected_")})
                                  for r in group),Counter()))))
    pairs=[]
    for row in rows:
        if row["policy"]!="adaptive": continue
        for other in rows:
            if (other["case"],other["repeat"])!=(row["case"],row["repeat"]) or other["policy"]=="adaptive": continue
            assert row["initial_hash"]==other["initial_hash"] and row["events_hash"]==other["events_hash"]
            common=sum(min(n,other["traversals"].get(k,0)) for k,n in row["traversals"].items())
            pairs.append(dict(case=row["case"],repeat=row["repeat"],control=other["policy"],
                score_delta=row["score"]-other["score"],common_keyed_traversals=common,
                adaptive_traversals=sum(row["traversals"].values()),control_traversals=sum(other["traversals"].values())))
    return dict(python=sys.version,platform=platform.platform(),outcome_stream_version=2,
        planning_seconds=planning_seconds,run_seconds=30,memory_mib=512,
        timing_scope="worker fixture construction, validated input load, simulation, output round trip and audits; process_seconds also includes startup and protocol output",
        summaries=summaries,pairs=pairs,rows=rows)


def integration():
    """All twelve event categories, variable durations and adaptive fallback."""
    from chronos_nexus.datasets import DatasetConfig,generate,load_initial,read_private_events
    start=perf_counter()
    with TemporaryDirectory() as temporary:
        bundle=Path(temporary)/"bundle"
        generate(bundle,DatasetConfig(8,24,4,4,12,8,seed=1119,event_seed=1719))
        s=load_initial(bundle); events=tuple(read_private_events(bundle))
    s=replace(s,routes=tuple(replace(e,travel_distribution=VARIABLE) for e in s.routes),
        configuration=replace(s.configuration,horizon=180,planning_horizon=120,
            budget=replace(s.configuration.budget,planning_seconds=.2,run_seconds=30)))
    p=AdaptivePlanner(allocation_policy=AllocationPolicy(horizon=120,reserve_minutes=0),planner_seed=2319)
    sim=Simulator(s,private_events=events,outcome_seed=1119)
    result=sim.run(p,control=RunGuard(30,512*2**20,start=start))
    assert loads(dumps(result),Result)==result
    sim.assert_conservation(); sim.repair.index.assert_consistent()
    assert not sim.rejected_plans and sim.events_handled==12 and result.status=="completed"
    return dict(world_seed=1119,event_seed=1719,outcome_seed=1119,planner_seed=2319,
        status=result.status,events=sim.events_handled,score=result.civilization_score,
        completed=result.statistics["completed_missions"].value,facilities=len(sim.finished),
        rejected=len(sim.rejected_plans),control=p.control_statistics,uncertainty=result.uncertainty_statistics,
        seconds=perf_counter()-start,peak_bytes=peak_memory_bytes())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker",nargs=3)
    parser.add_argument("--integration",action="store_true")
    parser.add_argument("--repeats",type=int,default=8)
    parser.add_argument("--planning-seconds",type=float,default=.5)
    parser.add_argument("--cases",nargs="+",choices=CASES,default=CASES)
    parser.add_argument("--output",default="benchmarks/phase11-results.json")
    args=parser.parse_args()
    if args.integration:
        data=integration()
        Path(args.output).write_text(json.dumps(data,indent=2),encoding="utf-8")
        print(json.dumps(data,indent=2)); return
    if args.worker:
        case,policy,repeat=args.worker
        print(json.dumps(worker(case,policy,int(repeat),args.planning_seconds))); return
    if args.repeats<1 or not 0<args.planning_seconds<=30: parser.error("invalid repetition count or planning allowance")
    rows=[]; path=Path(args.output); path.parent.mkdir(parents=True,exist_ok=True)
    for case in args.cases:
        for policy in POLICIES:
            for repeat in range(args.repeats):
                start=perf_counter()
                child=subprocess.run([sys.executable,"-m","benchmarks.phase11","--worker",case,policy,str(repeat),
                    "--planning-seconds",str(args.planning_seconds)],text=True,capture_output=True,timeout=45,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
                if child.returncode: raise RuntimeError(child.stderr)
                row=json.loads(child.stdout); row["process_seconds"]=perf_counter()-start; rows.append(row)
            data=report(rows,args.planning_seconds)
            path.write_text(json.dumps(data,indent=2),encoding="utf-8")
            summary=next(x for x in data["summaries"] if (x["case"],x["policy"])==(case,policy))
            print(f"{case:14} {policy:16} score={summary['mean_score']:.3f} ms={summary['median_ms']:.1f} stops={summary['stops']}",flush=True)
    print(f"Wrote {path}")


if __name__=="__main__": main()
