"""Fresh-process, paired Phase 10 comparisons. Run: python -m benchmarks.phase10.

Development fixtures are separate from seeded mixed cases. The latter are local
held-out exercises, not the professor's four-scale evaluation (Phase 12).
"""

import argparse
from dataclasses import replace
import json
from pathlib import Path
import platform
from random import Random
import statistics
import subprocess
import sys
from time import perf_counter

from chronos_nexus.allocation import AllocationPolicy
from chronos_nexus.hybrid import HybridPolicy, HybridScheduler
from chronos_nexus.infrastructure import InfrastructurePolicy
from chronos_nexus.io import dumps, loads
from chronos_nexus.models import Event, Mission, Rate
from chronos_nexus.output import Plan, Result
from chronos_nexus.planning import BaselinePlanner, Proposal
from chronos_nexus.schedule_reference import exact_schedule
from chronos_nexus.scheduling import GreedyScheduler, SchedulingLimits
from chronos_nexus.search_budget import SearchBudget, SearchStopped
from chronos_nexus.simulation import Simulator
from chronos_nexus.simulation_metrics import peak_memory_bytes
from tests.test_hybrid import conflict, donors
from tests.test_replanning import components
from tests.test_scheduling import tiny, observation


POLICIES = ("baseline", "pipeline", "no_local", "no_allocation", "hybrid_seed", "hybrid",
            "no_prediction", "no_reduction", "no_joint", "no_repair_order", "fixed_effort")
CASES = ("construction", "donors", "repair", "mixed2", "mixed4", "mixed8", "pruning")


def report(rows, repeats):
    """Only complete, equally bounded paired runs support a reduction percentage."""
    pairs = []
    for row in rows:
        if row["policy"] != "hybrid": continue
        other = next((x for x in rows if x["case"] == row["case"] and x["repeat"] == row["repeat"]
                      and x["policy"] == "no_reduction"),None)
        if other is None: continue
        complete = not row["stops"] and not other["stops"]
        rates = {}
        for key in ("schedule_candidates","path_expanded"):
            denominator = other["work"].get(key,0)
            rates[key+"_reduction_percent"] = (100*(1-row["work"].get(key,0)/denominator)
                                               if complete and denominator else None)
        pairs.append(dict(case=row["case"],repeat=row["repeat"],**rates,
                          reason="paired complete searches" if complete else "budget stop: unequal completed search"))
    return dict(python=sys.version,platform=platform.platform(),repeats=repeats,
                seed=1010,planning_seconds=2,search_fraction=.9,comparisons=pairs,rows=rows)


def scenario(case, seed=1010):
    if case == "construction": return conflict()
    if case == "donors": return donors()
    if case == "urgency":
        s = tiny(8,(Mission("valuable","a","c","fuel",1,6,20,1),))
        a,b,c = s.locations
        b = replace(b,resources={**b.resources,"food":replace(b.resources["food"],stock=2,consumption=Rate(1))})
        return replace(s,locations=(a,b,c))
    if case == "repair":
        return components(events=(Event("block",2,"route_unavailable","ab",1,recovery_time=9),
                                  Event("risk",4,"route_danger_increase","ax",.8)))
    if case == "pruning":
        return tiny(8, tuple(Mission(f"m{i:03}","a","b","food",1,8,1+i%4,1) for i in range(72)))
    n = int(case.removeprefix("mixed"))
    rng, template = Random(seed), tiny(16, ())
    locations, routes, ships, missions, events = [], [], [], [], []
    for i in range(n):
        names = {v.id:f"{v.id}{i}" for v in template.locations}
        locations.extend(replace(v,id=names[v.id]) for v in template.locations)
        routes.extend(replace(e,id=f"{e.id}{i}",origin=names[e.origin],destination=names[e.destination]) for e in template.routes)
        ships.append(replace(template.spacecraft[0],id=f"s{i}",location=f"a{i}"))
        missions.extend((Mission(f"long{i}",f"a{i}",f"c{i}","food",1,6,rng.randrange(4,7),1),
                         Mission(f"short{i}",f"a{i}",f"b{i}","food",1,4,rng.randrange(2,5),1),
                         Mission(f"return{i}",f"b{i}",f"a{i}","food",1,12,rng.randrange(2,5),1)))
        if i%2 == 0:
            events.append(Event(f"block{i}",2,"route_unavailable",f"ba{i}",1,recovery_time=7))
        else:
            m = Mission(f"new{i}",f"a{i}",f"b{i}","food",1,14,5,1,release_time=3)
            events.append(Event(f"mission{i}",3,"new_mission",m.id,1,mission=m))
    return replace(template,locations=tuple(locations),planet_count=sum(v.kind == "planet" for v in locations),
                   routes=tuple(routes),route_count=len(routes),
                   spacecraft=tuple(ships),missions=tuple(missions),events=tuple(events))


class LimitedComponent:
    """Equal shared allowance for controls. An interrupted non-anytime control
    returns its safe empty proposal; whole-run budgets remain outside Phase 10.
    """
    def __init__(self, inner, policy):
        self.inner, self.policy = inner, policy
        self.work, self.stops = {}, 0

    def __getattr__(self, name): return getattr(self.inner, name)

    def __call__(self, o):
        b = o.scoring.configuration.budget
        budget = SearchBudget(b.planning_seconds*(1-self.policy.reserve_fraction),
                              self.policy.work_limits(),b.memory_bytes,memory=peak_memory_bytes)
        try:
            with budget.activate(): proposal = self.inner(o)
        except SearchStopped:
            self.stops += 1
            proposal = Proposal(Plan(o.version,o.time))
        for k,v in budget.used.items(): self.work[k] = self.work.get(k,0)+v
        return proposal


def make_planner(name):
    hp = HybridPolicy()
    options = dict(allocation=True,allocation_policy=AllocationPolicy(horizon=30,reserve_minutes=0),
                   infrastructure_policy=InfrastructurePolicy(),
                   limits=SchedulingLimits(missions=64,units=32,path_states=300,path_generated=900,local_trials=12))
    if name == "baseline":
        inner = BaselinePlanner(allocation=False,infrastructure_policy=InfrastructurePolicy(method="id"))
    elif name in ("pipeline","no_local","no_allocation"):
        if name == "no_local": options["limits"] = replace(options["limits"],local_trials=0)
        if name == "no_allocation": options["allocation"] = False
        inner = GreedyScheduler(**options)
    else:
        ablations = dict(no_prediction="prediction",no_reduction="reduction",no_joint="joint",
                         no_repair_order="repair_order",fixed_effort="adaptive")
        if name in ablations: hp = replace(hp,**{ablations[name]:False})
        if name == "hybrid_seed": hp = replace(hp,trials=0)
        if name == "essential1": hp = replace(hp,essential_weight=1)
        if name == "essential4": hp = replace(hp,essential_weight=4)
        if name == "smooth15": hp = replace(hp,smoothing_minutes=15)
        if name == "smooth240": hp = replace(hp,smoothing_minutes=240)
        if name == "targets8": hp = replace(hp,targets=8,facilities=8)
        if name == "trials6": hp = replace(hp,trials=6)
        return HybridScheduler(policy=hp,**options)
    return LimitedComponent(inner,hp)


def worker(case, policy, seed):
    start = perf_counter()
    s = scenario(case,seed)
    # Same 2-second per-call allowance, 10% reserve and shared work limits for
    # every policy. A complete call can still overrun during noninterruptible work.
    s = replace(s,configuration=replace(s.configuration,budget=replace(s.configuration.budget,planning_seconds=2)))
    sim, planner = Simulator(s,outcome_seed=seed), make_planner(policy)
    result = sim.run(planner)
    # Include output materialization/round-trip validation in inclusive runtime.
    encoded = dumps(result)
    assert loads(encoded,Result) == result
    elapsed = perf_counter()-start
    sim.assert_conservation(); sim.repair.index.assert_consistent()
    work = (planner.work if isinstance(planner,LimitedComponent) else
            {k.removeprefix("work_"):v for k,v in planner.hybrid_statistics.items() if k.startswith("work_")})
    trace = [dict(call=x.call,time=x.time,elapsed=x.elapsed,score=x.score,operator=x.operator,
                  accepted=x.accepted,work=x.work) for x in result.hybrid_trace]
    return dict(case=case,policy=policy,seed=seed,locations=len(s.locations),routes=len(s.routes),
        missions=len(s.missions),score=result.civilization_score,seconds=elapsed,
        simulation_seconds=result.statistics["execution_seconds"].value,peak_bytes=peak_memory_bytes(),
        shortages=result.statistics["resource_shortages"].value,
        completed=result.statistics["completed_missions"].value,failed=result.statistics["failed_missions"].value,
        cost=result.statistics["transportation_cost"].value,risk=result.statistics["total_risk"].value,
        waste=result.statistics["resource_waste"].value,rejected=len(sim.rejected_plans),
        work=work,statistics=result.hybrid_statistics,trace=trace,
        stops=planner.stops if isinstance(planner,LimitedComponent) else result.hybrid_statistics.get("budget_stops",0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker",nargs=3,metavar=("CASE","POLICY","SEED"))
    parser.add_argument("--reference",action="store_true",help="restricted tiny exact scheduling comparison")
    parser.add_argument("--output",default="benchmarks/phase10-results.json")
    parser.add_argument("--repeats",type=int,default=3)
    parser.add_argument("--cases",nargs="+",default=CASES)
    parser.add_argument("--policies",nargs="+",default=POLICIES)
    args = parser.parse_args()
    if args.reference:
        s = tiny(8,(Mission("long","a","c","food",1,6,5,1),Mission("short1","a","b","food",1,4,3,1),
                    Mission("short2","a","b","food",1,8,3,1)))
        o = observation(s)
        rows = []
        for name in ("baseline","no_local","pipeline","hybrid"):
            p = make_planner(name)
            start = perf_counter(); proposal = p(o); elapsed = perf_counter()-start
            mids = {a.mission_id for a in proposal.plan.assignments} | {mid for j in proposal.plan.jobs for mid in j.cargo_assignments}
            value = sum(m.priority*m.importance for m in o.missions if m.id in mids)
            rows.append(dict(policy=name,value=value,seconds=elapsed,states=p.states))
        start = perf_counter(); exact = exact_schedule(o); elapsed = perf_counter()-start
        rows.append(dict(policy="exact",value=float(exact.value),seconds=elapsed,states=exact.states,complete=exact.complete))
        Path(args.output).write_text(json.dumps(dict(rows=rows),indent=2),encoding="utf-8")
        print(json.dumps(rows,indent=2))
        return
    if args.worker:
        case,policy,seed = args.worker
        print(json.dumps(worker(case,policy,int(seed))))
        return
    if args.repeats < 1: parser.error("repeats must be positive")
    rows = []
    output = Path(args.output)
    output.parent.mkdir(parents=True,exist_ok=True)
    for case in args.cases:
        for policy in args.policies:
            for repeat in range(args.repeats):
                began = perf_counter()
                completed = subprocess.run([sys.executable,"-m","benchmarks.phase10","--worker",case,policy,"1010"],
                    text=True,capture_output=True)
                if completed.returncode:
                    raise RuntimeError(completed.stderr)
                row = json.loads(completed.stdout)
                row["process_seconds"] = perf_counter()-began
                row["repeat"] = repeat
                rows.append(row)
            print(f"{case:14} {policy:17} score={statistics.median(x['score'] for x in rows[-args.repeats:]):7.3f} "
                  f"ms={1000*statistics.median(x['seconds'] for x in rows[-args.repeats:]):9.2f}",flush=True)
            output.write_text(json.dumps(report(rows,args.repeats),indent=2),encoding="utf-8")
    print(f"Wrote {output}")


if __name__ == "__main__": main()
