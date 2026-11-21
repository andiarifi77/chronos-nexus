"""Reproducible, sequential Phase 12 experiments with retained raw outcomes."""

import argparse
from dataclasses import asdict, replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from time import perf_counter
import zipfile

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/"benchmarks/phase12"
DATA=ROOT/"datasets/phase12"
SCALES=("small","medium","large","extreme")
WORLD_SEED,EVENT_SEED=1201,2201


def write(path,value):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix(path.suffix+".tmp")
    temporary.write_text(json.dumps(value,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    os.replace(temporary,path)


def digest(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""): h.update(block)
    return h.hexdigest()


def source():
    files={str(p.relative_to(ROOT)).replace("\\","/"):digest(p) for p in sorted((ROOT/"chronos_nexus").glob("*.py"))}
    return dict(sha256=hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest(),files=files)


def hardware():
    info=dict(recorded_utc=datetime.now(timezone.utc).isoformat(),python=sys.version,executable=sys.executable,
        implementation=platform.python_implementation(),platform=platform.platform(),machine=platform.machine(),
        processor=platform.processor(),logical_processors=os.cpu_count(),python_hash_seed=0,
        available_disk_bytes=shutil.disk_usage(ROOT).free,
        benchmark_parallelism=1,power_mode="not controlled",thermal_state="not controlled")
    if os.name=="nt":
        import ctypes as c
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            info["processor"]=winreg.QueryValueEx(key,"ProcessorNameString")[0].strip()
        class Memory(c.Structure):
            _fields_=[("length",c.c_ulong), ("load",c.c_ulong)]+[(name,c.c_ulonglong) for name in
                ("total_physical","available_physical","total_pagefile","available_pagefile","total_virtual","available_virtual","extended")]
        memory=Memory(); memory.length=c.sizeof(memory)
        if c.windll.kernel32.GlobalMemoryStatusEx(c.byref(memory)):
            info.update(physical_memory_bytes=memory.total_physical,available_memory_bytes=memory.available_physical)
        info.update(physical_cores=None,physical_cores_source="optional separately recorded hardware query")
    return info


def snapshot():
    archive=OUTPUT/"reference-phase11.zip"
    if archive.exists(): return
    OUTPUT.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for p in sorted((ROOT/"chronos_nexus").glob("*.py")): z.write(p,p.relative_to(ROOT))
    write(OUTPUT/"reference-source.json",dict(source=source(),archive_sha256=digest(archive)))


def reference():
    destination=DATA/"reference"
    if not destination.exists():
        destination.mkdir(parents=True)
        with zipfile.ZipFile(OUTPUT/"reference-phase11.zip") as z:
            for name in z.namelist():
                path=(destination/name).resolve()
                if not path.is_relative_to(destination.resolve()): raise ValueError("unsafe snapshot entry")
            z.extractall(destination)
    return destination


def prepare(scales):
    from chronos_nexus.datasets import DatasetConfig,generate
    from chronos_nexus.simulation_metrics import peak_memory_bytes
    snapshot()
    if not (OUTPUT/"hardware.json").exists(): write(OUTPUT/"hardware.json",hardware())
    for scale in scales:
        destination=DATA/scale
        if destination.exists():
            print(f"Reusing {destination}",flush=True); continue
        print(f"Generating full {scale} bundle",flush=True)
        start=perf_counter()
        manifest=generate(destination,DatasetConfig.preset(scale,seed=WORLD_SEED,event_seed=EVENT_SEED))
        write(OUTPUT/"inputs"/(scale+".json"),dict(manifest=manifest,generation_seconds=perf_counter()-start,
            generator_process_peak_bytes=peak_memory_bytes(),generator_source=source()["sha256"]))
        print(f"Generated {scale}: {sum(f['bytes'] for f in manifest['files'].values()):,} bytes in {perf_counter()-start:.3f}s",flush=True)


def policy_options(policy):
    base=["--scheduler","greedy","--uncertainty","off","--infrastructure","auto","--allocation","flow"]
    if policy=="baseline": return ["--scheduler","baseline","--routing","direct","--infrastructure","id","--allocation","off"]
    if policy=="seed": return ["--scheduler","greedy","--local-trials","0","--uncertainty","off","--infrastructure","id","--allocation","off"]
    if policy=="greedy": return base
    if policy=="reactive": return base[:-1]+["off"]
    if policy=="full": return base+["--replanning","full"]
    if policy=="reuse": return base+["--path-reuse","bounds"]
    if policy in ("hybrid","unpruned"):
        return ["--scheduler","hybrid","--uncertainty","off","--hybrid-trials","12"]+(
            ["--hybrid-ablation","reduction"] if policy=="unpruned" else [])
    if policy in ("adaptive","fixed"):
        return ["--scheduler","adaptive","--uncertainty","aware"]+(
            ["--control-mode","fixed","--fixed-algorithm","hybrid"] if policy=="fixed" else [])
    raise ValueError(policy)


def one_run(case,policy,repeat,*,budget=30,planning=.25,horizon=360,revision="optimized",group="scales",force=False):
    from chronos_nexus.io import load,to_data
    from chronos_nexus.output import Result
    from chronos_nexus.runtime import unavailable_result
    directory=OUTPUT/group/f"{case}-{policy}-{repeat}-{revision}"
    directory.mkdir(parents=True,exist_ok=True)
    summary=directory/"record.json"
    if summary.exists():
        if not force:
            print(f"Recorded {directory.name}; skipping",flush=True); return json.loads(summary.read_text())
        archived=OUTPUT/"archive"/group/(directory.name+"-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f"))
        if not (directory.resolve().is_relative_to(OUTPUT.resolve()) and archived.resolve().is_relative_to(OUTPUT.resolve())):
            raise ValueError("archive paths must stay inside experiment output")
        archived.parent.mkdir(parents=True,exist_ok=True)
        directory.rename(archived); directory.mkdir()
    input_path=DATA/case if case in SCALES else DATA/"cases"/(case+".json")
    input_record=(json.loads((OUTPUT/"inputs"/(case+".json")).read_text()) if case in SCALES
                  else dict(sha256=digest(input_path)))
    if case in SCALES:
        for name,details in input_record["manifest"]["files"].items():
            if digest(input_path/name)!=details["sha256"]: raise ValueError("input hash changed")
    result_path=directory/"result.json"
    command=[sys.executable,"-m","chronos_nexus","simulate",str(input_path),str(result_path),
        "--limits","process","--horizon",str(horizon),"--planning-horizon","120",
        "--run-seconds",str(budget),"--planning-seconds",str(planning),"--memory-mib","512",
        "--outcome-seed",str(3201+repeat),"--planner-seed",str(4201+repeat),*policy_options(policy)]
    cwd=reference() if revision=="reference" else ROOT
    env=dict(os.environ,PYTHONHASHSEED="0",PYTHONPATH=str(cwd))
    start=perf_counter()
    started_utc=datetime.now(timezone.utc).isoformat()
    try:
        child=subprocess.run(command,cwd=cwd,env=env,text=True,capture_output=True,timeout=budget+30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
    except subprocess.TimeoutExpired as exc:
        child=SimpleNamespace(returncode=124,stdout=str(exc.stdout or ""),stderr="Outer harness timeout: "+str(exc))
    process_seconds=perf_counter()-start
    (directory/"stdout.txt").write_text(child.stdout,encoding="utf-8")
    (directory/"stderr.txt").write_text(child.stderr,encoding="utf-8")
    sidecar=Path(str(result_path)+".control.json")
    controls=json.loads(sidecar.read_text()) if sidecar.exists() else {}
    result=load(result_path,Result) if result_path.exists() else unavailable_result("no worker result")
    raw=to_data(result)
    record=dict(case=case,policy=policy,repeat=repeat,revision=revision,group=group,command=command,cwd=str(cwd),
        source_sha256=(json.loads((OUTPUT/"reference-source.json").read_text())["source"]["sha256"]
                       if revision=="reference" else source()["sha256"]),input=input_record,
        run_seconds=budget,planning_seconds=planning,memory_mib=512,horizon=horizon,planning_horizon=120,
        world_seed=WORLD_SEED if case in (*SCALES,"events") else (1101 if case=="uncertain" else None),
        event_seed=EVENT_SEED if case in (*SCALES,"events","uncertain") else None,
        outcome_seed=3201+repeat,planner_seed=4201+repeat,started_utc=started_utc,
        exit_code=child.returncode,process_seconds=process_seconds,control=controls,
        failure_reason=controls.get("reason") or (child.stderr.strip() if child.returncode else ""),
        attempt_status="error" if child.returncode not in (0,3) else result.status,
        status=result.status,observed_time=result.runtime_statistics.get("observed_simulation_time"),
        statistics=raw["statistics"],score_components=raw["score_components"],diagnostics=raw["diagnostics"],
        counters={k:raw[k] for k in ("routing_statistics","allocation_statistics","scheduling_statistics",
            "infrastructure_statistics","replanning_statistics","hybrid_statistics","control_statistics","uncertainty_statistics")},
        hybrid_trace=raw["hybrid_trace"],control_trace=raw["control_trace"])
    write(summary,record)
    print(f"{case:12} {policy:10} r{repeat} {revision:9} {result.status:14} score={result.civilization_score} elapsed={process_seconds:.2f}s",flush=True)
    return record


CASE_POLICIES={
    "construction":("seed","greedy","hybrid","adaptive","fixed"),
    "shortage":("seed","reactive","greedy","hybrid","adaptive"),
    "repair":("greedy","full","reuse"),
    "bottleneck":("seed","greedy","hybrid"),
    "impossible":("seed","greedy","hybrid","adaptive"),
    "uncertain":("seed","greedy","hybrid","adaptive","fixed"),
    "pruning":("hybrid","unpruned"),
    "events":("seed","greedy","hybrid","adaptive","fixed"),
}


def prepare_cases():
    from chronos_nexus.datasets import DatasetConfig,generate,load_initial,read_private_events
    from chronos_nexus.io import save
    from chronos_nexus.models import Mission
    from tests.test_allocation import famine
    from tests.test_hybrid import conflict
    from tests.test_replanning import repair_fixture
    from tests.test_scheduling import tiny
    from benchmarks.phase11 import scenario as uncertain_scenario
    s=tiny(12,tuple(Mission(f"m{i}","a","b","food" if i%2 else "fuel",2,4+i,1+i%3,1) for i in range(8)))
    bottleneck=replace(s,routes=tuple(replace(e,capacity=2) for e in s.routes),
        spacecraft=(*s.spacecraft,replace(s.spacecraft[0],id="t")))
    impossible=tiny(8,(Mission("disconnected","a","c","food",1,8,5,1),
        Mission("too_large","a","b","food",1000,8,5,1),
        Mission("capability","a","b","food",1,8,5,1,("missing",))))
    impossible=replace(impossible,routes=impossible.routes[:2],route_count=2)
    cases=dict(construction=conflict(),shortage=famine(60,supply=100,stock=20,consumption=1),
        repair=repair_fixture(12),bottleneck=bottleneck,impossible=impossible,
        uncertain=uncertain_scenario("disruptions",EVENT_SEED),
        pruning=tiny(8,tuple(Mission(f"m{i:03}","a","b","food",1,8,1+i%4,1) for i in range(72))))
    with TemporaryDirectory(dir=DATA) as tmp:
        generate(Path(tmp)/"bundle",DatasetConfig(8,24,4,4,12,8,seed=WORLD_SEED,event_seed=EVENT_SEED))
        s=load_initial(Path(tmp)/"bundle")
        cases["events"]=replace(s,events=tuple(read_private_events(Path(tmp)/"bundle")),
            configuration=replace(s.configuration,horizon=180,planning_horizon=120))
    folder=DATA/"cases"; folder.mkdir(exist_ok=True,parents=True)
    frozen=OUTPUT/"fixtures"; frozen.mkdir(exist_ok=True,parents=True)
    for name,s in cases.items():
        destination=folder/(name+".json")
        if not destination.exists(): save(s,destination)
        if not (frozen/destination.name).exists(): shutil.copyfile(destination,frozen/destination.name)
    write(OUTPUT/"cases.json",{name:dict(sha256=digest(folder/(name+".json")),horizon=s.configuration.horizon,
        planets=s.planet_count,locations=len(s.locations),routes=s.route_count,missions=len(s.missions),
        events=len(s.events),policies=CASE_POLICIES[name]) for name,s in cases.items()})


def adversarial(repeats,cases,force=False,planning=.5):
    prepare_cases()
    specs=json.loads((OUTPUT/"cases.json").read_text())
    for case in cases:
        for repeat in range(repeats):
            for policy in CASE_POLICIES[case]:
                one_run(case,policy,repeat,budget=30,planning=planning,horizon=specs[case]["horizon"],group="adversarial",force=force)


def profile(input_path,output,kind,revision):
    if revision=="reference": sys.path.insert(0,str(reference()))
    import cProfile,pstats
    from chronos_nexus.io import load
    from chronos_nexus.runner import execute
    from chronos_nexus.simulation_metrics import peak_memory_bytes
    profiler=cProfile.Profile(); start=perf_counter()
    if kind=="load": value=profiler.runcall(load,input_path)
    else:
        value=profiler.runcall(execute,dict(input=str(input_path),scheduler="adaptive",horizon=360,
            planning_horizon=120,run_seconds=15,planning_seconds=.25,allocation="flow",outcome_seed=3201,planner_seed=4201))
    elapsed=perf_counter()-start
    destination=OUTPUT/"profiles"/output; destination.parent.mkdir(parents=True,exist_ok=True)
    profiler.dump_stats(str(destination)+".prof")
    stats=pstats.Stats(profiler)
    rows=[dict(file=key[0],line=key[1],function=key[2],primitive_calls=v[0],calls=v[1],own_seconds=v[2],cumulative_seconds=v[3])
          for key,v in stats.stats.items()]
    write(str(destination)+".json",dict(kind=kind,revision=revision,input=str(input_path),seconds=elapsed,
        peak_bytes=peak_memory_bytes(),total_calls=stats.total_calls,
        cumulative=sorted(rows,key=lambda r:-r["cumulative_seconds"])[:40],
        own=sorted(rows,key=lambda r:-r["own_seconds"])[:40]))
    print(f"Profile {output}: {elapsed:.3f}s, {stats.total_calls:,} calls",flush=True)


def load_worker(input_path,revision,kind="load"):
    if revision=="reference": sys.path.insert(0,str(reference()))
    from chronos_nexus.io import load
    from chronos_nexus.simulation_metrics import peak_memory_bytes
    start=perf_counter(); s=load(input_path); elapsed=perf_counter()-start
    if kind=="snapshot":
        from chronos_nexus.simulation import Simulator
        sim=Simulator(s)
        start=perf_counter()
        for _ in range(10): sim.observation()
        elapsed=perf_counter()-start
    print(json.dumps(dict(revision=revision,kind=kind,seconds=elapsed,peak_bytes=peak_memory_bytes(),
        planets=s.planet_count,routes=s.route_count,missions=len(s.missions))))


def loading(repeats,kind="load"):
    rows=[]
    for case in ("small","medium"):
        for repeat in range(repeats):
            for revision in ("reference","optimized"):
                command=[sys.executable,"-m","benchmarks.phase12","load-worker",str(DATA/case/"initial.json"),
                         "--revision",revision,"--kind",kind]
                start=perf_counter()
                child=subprocess.run(command,cwd=ROOT,text=True,capture_output=True,check=True,timeout=60,
                    env=dict(os.environ,PYTHONHASHSEED="0"),
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
                row=json.loads(child.stdout); row.update(case=case,repeat=repeat,process_seconds=perf_counter()-start)
                rows.append(row)
                print(f"Load {case} {revision} r{repeat}: {row['seconds']:.3f}s",flush=True)
                write(OUTPUT/("loading.json" if kind=="load" else "snapshots.json"),dict(rows=rows,source=source(),
                    scope="load wall time or ten fixed-state observations; process_seconds also includes setup/imports/startup/protocol output"))


def component_worker(kind,policy,instance):
    from fractions import Fraction as F
    from random import Random
    from itertools import combinations
    from chronos_nexus.simulation_metrics import peak_memory_bytes
    start=perf_counter()
    if kind=="knapsack":
        from chronos_nexus.knapsack import Item,exact_knapsack,greedy_knapsack
        rng=Random(5201+instance)
        items=[Item(str(i),rng.randrange(1,16),F(rng.randrange(1,31))) for i in range(12)]
        budget=30; states=0; complete=True
        if policy=="subsets":
            best=F(0)
            for mask in range(1<<len(items)):
                states+=1; subset=[x for i,x in enumerate(items) if mask&(1<<i)]
                if sum(x.cost for x in subset)<=budget: best=max(best,sum((x.value for x in subset),F(0)))
            value=best
        else:
            result=(exact_knapsack(items,budget) if policy=="dp" else
                    greedy_knapsack(items,budget,max_trials=0 if policy=="greedy" else 96))
            value,states=result.value,result.states if policy=="dp" else result.trials
        specification=dict(seed=5201+instance,budget=budget,items=[dict(id=x.id,cost=x.cost,value=float(x.value)) for x in items])
    else:
        from chronos_nexus.models import Mission
        from chronos_nexus.hybrid import HybridScheduler,HybridPolicy
        from chronos_nexus.scheduling import GreedyScheduler,SchedulingLimits
        from chronos_nexus.schedule_reference import exact_schedule
        from chronos_nexus.schedule_validation import validate_schedule
        from chronos_nexus.output import Plan
        from chronos_nexus.planning import Proposal
        from tests.test_scheduling import tiny,observation
        if kind=="pruning":
            s=tiny(8,tuple(Mission(f"m{i:03}","a","b","food",1,8,1+i%4,1) for i in range(72)))
        else:
            s=tiny(8,(Mission("long","a","c","food",1,6,5+instance,1),
                Mission("short1","a","b","food",1,4,3,1),Mission("short2","a","b","food",1,8,3+instance,1)))
        s=replace(s,configuration=replace(s.configuration,budget=replace(s.configuration.budget,planning_seconds=10)))
        o=observation(s); complete=True
        work={}; trace=[]
        if policy=="exact":
            answer=exact_schedule(o); complete=answer.complete; states=answer.states
            proposal=Proposal(Plan(o.version,o.time,jobs=answer.jobs))
        else:
            if policy in ("hybrid","pruned","unpruned"):
                p=HybridScheduler(allocation=False,policy=HybridPolicy(trials=4,targets=16,reduction=policy!="unpruned"))
            else: p=GreedyScheduler(allocation=False,limits=SchedulingLimits(local_trials=0 if policy=="greedy" else 12))
            proposal=p(o); states=p.states
            work=dict(getattr(p,"hybrid_statistics",{}))
            trace=list(getattr(p,"hybrid_trace",()))
            complete=not work.get("budget_stops",0) and not p.scheduling_statistics.get("incomplete_paths",0)
        validate_schedule(o,proposal)
        scheduled={m for j in proposal.plan.jobs for m in j.cargo_assignments}
        value=sum(m.priority*m.importance for m in s.missions if m.id in scheduled)
        specification=dict(missions=[asdict(m) for m in s.missions],horizon=8,ships=1,static=True)
    row=dict(kind=kind,policy=policy,instance=instance,value=float(value),complete=complete,states=states,
        seconds=perf_counter()-start,peak_bytes=peak_memory_bytes(),specification=specification)
    if kind!="knapsack": row.update(work=work,trace=trace)
    print(json.dumps(row))


def components(repeats):
    rows=[]
    for kind,policies,count in (("knapsack",("subsets","dp","greedy","improved"),3),
                                ("schedule",("exact","greedy","improved","hybrid"),3),
                                ("pruning",("pruned","unpruned"),1)):
        for instance in range(count):
            for repeat in range(repeats):
                for policy in policies:
                    start=perf_counter()
                    child=subprocess.run([sys.executable,"-m","benchmarks.phase12","component-worker",kind,policy,str(instance)],
                        cwd=ROOT,env=dict(os.environ,PYTHONHASHSEED="0"),text=True,capture_output=True,timeout=45,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0,check=True)
                    row=json.loads(child.stdout); row.update(repeat=repeat,process_seconds=perf_counter()-start)
                    rows.append(row)
                    write(OUTPUT/"components.json",dict(rows=rows,source=source()))
            print(f"Completed {kind} instance {instance}",flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    prep=sub.add_parser("prepare"); prep.add_argument("--scales",nargs="+",choices=SCALES,default=SCALES)
    scale=sub.add_parser("scales")
    scale.add_argument("--scales",nargs="+",choices=SCALES,default=SCALES)
    scale.add_argument("--policies",nargs="+",default=("seed","adaptive"))
    scale.add_argument("--repeats",type=int,default=3)
    scale.add_argument("--run-seconds",type=float,default=30)
    scale.add_argument("--planning-seconds",type=float,default=.25)
    scale.add_argument("--revision",choices=("reference","optimized"),default="optimized")
    scale.add_argument("--group",choices=("scales","defaults"),default="scales")
    scale.add_argument("--force",action="store_true",help="archive existing run directories and rerun the same seeds")
    prof=sub.add_parser("profile"); prof.add_argument("input",type=Path); prof.add_argument("output")
    prof.add_argument("--kind",choices=("load","simulation"),default="load")
    prof.add_argument("--revision",choices=("reference","optimized"),default="reference")
    adv=sub.add_parser("adversarial"); adv.add_argument("--repeats",type=int,default=3)
    adv.add_argument("--cases",nargs="+",choices=CASE_POLICIES,default=tuple(CASE_POLICIES))
    adv.add_argument("--force",action="store_true")
    adv.add_argument("--planning-seconds",type=float,default=.5)
    loading_parser=sub.add_parser("loading"); loading_parser.add_argument("--repeats",type=int,default=3)
    loading_parser.add_argument("--kind",choices=("load","snapshot"),default="load")
    lw=sub.add_parser("load-worker"); lw.add_argument("input",type=Path)
    lw.add_argument("--revision",choices=("reference","optimized"),required=True)
    lw.add_argument("--kind",choices=("load","snapshot"),default="load")
    comp=sub.add_parser("components"); comp.add_argument("--repeats",type=int,default=3)
    cw=sub.add_parser("component-worker"); cw.add_argument("kind",choices=("knapsack","schedule","pruning"))
    cw.add_argument("policy"); cw.add_argument("instance",type=int)
    args=parser.parse_args()
    if args.action=="prepare": prepare(args.scales)
    elif args.action=="profile": profile(args.input,args.output,args.kind,args.revision)
    elif args.action=="adversarial": adversarial(args.repeats,args.cases,args.force,args.planning_seconds)
    elif args.action=="loading": loading(args.repeats,args.kind)
    elif args.action=="load-worker": load_worker(args.input,args.revision,args.kind)
    elif args.action=="components": components(args.repeats)
    elif args.action=="component-worker": component_worker(args.kind,args.policy,args.instance)
    elif args.action=="scales":
        for case in args.scales:
            for repeat in range(args.repeats if case in ("small","medium") else 1):
                for policy in args.policies:
                    one_run(case,policy,repeat,budget=args.run_seconds,planning=args.planning_seconds,revision=args.revision,
                            force=args.force,group=args.group)


if __name__=="__main__": main()
