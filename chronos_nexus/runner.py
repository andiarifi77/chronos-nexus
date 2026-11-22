"""Bounded CLI execution and streaming, atomic checkpoints."""

from dataclasses import fields, is_dataclass, replace
import json
import os
from pathlib import Path
from time import perf_counter, sleep

from .runtime import RunGuard, RunLimit, unavailable_result


class Encoder(json.JSONEncoder):
    def default(self, value):
        if is_dataclass(value): return {f.name:getattr(value,f.name) for f in fields(value)}
        return super().default(value)


def replace_file(source, destination, guard=None, *, output=False):
    """Retry transient Windows sharing/access failures, keeping the old file.

    Four attempts and at most 140 ms of sleep; cooperative deadlines still
    apply. Permanent permission errors and other OS errors remain explicit.
    """
    for attempt in range(4):
        if guard is not None:
            guard.check("output" if output else "checkpoint",output=output)
        try:
            os.replace(source,destination)
            return
        except PermissionError as exc:
            if getattr(exc,"winerror",None) not in (5,32,33) or attempt==3:
                raise
            delay=.02 * 2**attempt
            if guard is not None:
                delay=min(delay,guard.remaining(output=output))
            sleep(delay)


def atomic_result(result, path, guard=None, *, output=False):
    result.validate()
    destination = Path(path)
    temporary = destination.with_suffix(destination.suffix+".tmp")
    try:
        with temporary.open("w",encoding="utf-8",newline="\n") as stream:
            buffer, size = [], 0
            for chunk in Encoder(indent=2,allow_nan=False).iterencode(result):
                buffer.append(chunk); size += len(chunk)
                if size >= 65536:
                    if guard is not None: guard.check("output" if output else "checkpoint",output=output)
                    stream.write("".join(buffer)); buffer,size = [],0
            if guard is not None: guard.check("output" if output else "checkpoint",output=output)
            stream.write("".join(buffer)+"\n")
            stream.flush()
        replace_file(temporary,destination,guard,output=output)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_metadata(data,path):
    path = Path(path); temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data,allow_nan=False),encoding="utf-8")
    replace_file(temporary,path)


def make_planner(args, scenario):
    from .allocation import AllocationPolicy
    from .infrastructure import InfrastructurePolicy
    from .scheduling import GreedyScheduler, SchedulingLimits
    from .planning import BaselinePlanner
    from .uncertainty import UncertaintyPolicy
    ap = AllocationPolicy(horizon=args.get("planning_horizon") or scenario.configuration.planning_horizon,
                          reserve_minutes=args.get("reserve_minutes",60))
    ip = InfrastructurePolicy(method=args.get("infrastructure","auto"))
    limits = SchedulingLimits(local_trials=args.get("local_trials",12))
    name = args.get("scheduler","greedy")
    uncertainty = args.get("uncertainty") or ("aware" if name=="adaptive" else "off")
    up = UncertaintyPolicy() if uncertainty=="aware" else None
    if name == "adaptive":
        from .control import AdaptivePlanner,ControlPolicy
        return AdaptivePlanner(policy=ControlPolicy(mode=args.get("control_mode","adaptive"),
            fixed_algorithm=args.get("fixed_algorithm","greedy"),target_quality=args.get("target_quality",75),
            uncertainty=uncertainty=="aware"),planner_seed=args.get("planner_seed",0),
            allocation=args.get("allocation","flow")=="flow",
            allocation_policy=ap,infrastructure_policy=ip,limits=limits,replanning=args.get("replanning","incremental"))
    if name == "baseline":
        from .validation import check
        check(up is None,"--uncertainty aware requires a timed scheduler (greedy, hybrid or adaptive)")
        return BaselinePlanner(routing=args.get("routing","dijkstra"),allocation=args.get("allocation","flow")=="flow",
                               allocation_policy=ap,infrastructure_policy=ip)
    extra = {}
    if name == "hybrid":
        from .hybrid import HybridScheduler,HybridPolicy
        planner_type = HybridScheduler
        ablation = args.get("hybrid_ablation","none")
        extra["policy"] = HybridPolicy(trials=args.get("hybrid_trials",24),**({ablation:False} if ablation!="none" else {}))
    else: planner_type = GreedyScheduler
    return planner_type(allocation=args.get("allocation","flow")=="flow",allocation_policy=ap,infrastructure_policy=ip,
        limits=limits,replanning=args.get("replanning","incremental"),reuse_bounds=args.get("path_reuse","off")=="bounds",
        uncertainty_policy=up,**extra)


def execute(args, *, start=None, checkpoint_path=None, configuration_path=None, kernel_memory_overhead=None):
    from .datasets import load_initial,read_private_events
    from .io import load
    from .simulation import Simulator
    from .validation import check
    start = perf_counter() if start is None else start
    seconds = 120. if args.get("run_seconds") is None else args["run_seconds"]
    mib = 512 if args.get("memory_mib") is None else args["memory_mib"]
    from sys import maxsize
    check(0 < mib <= maxsize/2**20,"memory limit must be positive, finite and representable")
    memory = int(mib*2**20)
    guard = RunGuard(seconds,memory,start=start)
    planning = args.get("planning_seconds")
    check(planning is None or (type(planning) in (int,float) and 0 < planning < float("inf")),
          "planning seconds must be positive and finite")
    source = Path(args["input"])
    files = [source] if not source.is_dir() else [source/"initial.json",source/"events.private.jsonl"]
    if sum(p.stat().st_size for p in files if p.exists()) > memory:
        raise RunLimit("loading: input bytes alone exceed declared memory allowance")
    guard.check("loading")
    initial = files[0]
    if (args.get("scheduler") == "adaptive" and args.get("control_mode","adaptive") == "adaptive"
            and initial.stat().st_size >= 64 * 2**20):
        from .stream_input import read_scenario
        with initial.open(encoding="utf-8-sig") as stream:
            scenario = read_scenario(stream, compact=True)
    else:
        scenario = load_initial(source) if source.is_dir() else load(source)
    b = scenario.configuration.budget
    guard.seconds,guard.memory_bytes = min(seconds,b.run_seconds),min(memory,b.memory_bytes)
    guard.reserve = b.output_reserve_fraction
    if kernel_memory_overhead is not None:
        from .process_limits import set_posix_memory
        set_posix_memory(max(1,guard.memory_bytes-kernel_memory_overhead))
    # Effective ceilings also govern direct planners and controller observations.
    b = replace(b,run_seconds=guard.seconds,memory_bytes=guard.memory_bytes,
                planning_seconds=min(b.planning_seconds,b.planning_seconds if args.get("planning_seconds") is None
                                     else args["planning_seconds"],guard.seconds))
    config = replace(scenario.configuration,budget=b)
    if args.get("horizon") is not None: config = replace(config,horizon=args["horizon"])
    if args.get("planning_horizon") is not None: config = replace(config,planning_horizon=args["planning_horizon"])
    if configuration_path is not None:
        atomic_metadata(dict(seconds=guard.seconds,memory_bytes=guard.memory_bytes),configuration_path)
    guard.check("loading")
    planner = make_planner(args,scenario)
    sim = Simulator._from_input(scenario, config, read_private_events(source) if source.is_dir() else None,
                                args.get("outcome_seed",0),args.get("replanning","incremental"))
    del scenario
    # Full-world accounting and publication can be expensive even for a narrow
    # search. Preserve the initial checkpoint and space later snapshots by size.
    checkpoint_interval = (max(.5, min(guard.seconds / 2, len(sim.sites) / 150))
                           if len(sim.sites) >= 64 else .5)
    last = [-float("inf")]
    def checkpoint(world,policy):
        if checkpoint_path is None or perf_counter()-last[0] < checkpoint_interval: return
        world.assert_conservation()
        value = world.result(perf_counter()-start,policy)
        value = guard.annotate(value,"resource_limit")
        value = replace(value,runtime_statistics=dict(value.runtime_statistics,observed_simulation_time=world.time,
                         requested_horizon=world.config.horizon),diagnostics=(*value.diagnostics,
                         f"Validated checkpoint through minute {world.time}; simulation did not certify the remaining horizon."))
        atomic_result(value,checkpoint_path,guard)
        last[0] = perf_counter()
    # Fixed planners also get a shared cooperative call allowance. They cannot
    # return a partial speculative candidate; their safe fallback retains holds.
    if not hasattr(planner,"bind_run"):
        from .bounded import BoundedPlanner
        planner = BoundedPlanner(planner,guard)
    result = sim.run(planner,control=guard,checkpoint=checkpoint)
    result = replace(result,diagnostics=(*result.diagnostics,
        "End-to-end process timing and budget compliance are reported in the adjacent .control.json file."))
    return result,guard
