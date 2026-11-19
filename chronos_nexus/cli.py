"""Phase 2 commands validate, summarize, and normalize scenario JSON."""

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .graph import DynamicGraph
from .io import load, save
from .output import Result
from .scenario import Scenario
from .validation import ValidationError


def main(argv=None):
    parser = argparse.ArgumentParser(prog="chronos-nexus")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("simulate", help="execute simulation with routing and proactive allocation")
    run.add_argument("input", help="scenario JSON or generated bundle directory")
    run.add_argument("output", help="result JSON path")
    run.add_argument("--horizon", type=int)
    run.add_argument("--outcome-seed", type=int, default=0)
    methods = ("dijkstra","astar","pareto","bounded")
    run.add_argument("--routing",choices=("direct",*methods),default="dijkstra",
                     help="router for --scheduler baseline; greedy uses bounded time/fuel search")
    run.add_argument("--allocation", choices=("flow", "off"), default="flow")
    run.add_argument("--planning-horizon", type=int, help="bounded prediction/replanning horizon in minutes")
    run.add_argument("--reserve-minutes", type=int, default=60)
    run.add_argument("--scheduler",choices=("greedy","baseline"),default="greedy")
    run.add_argument("--local-trials",type=int,default=12)
    run.add_argument("--infrastructure",choices=("auto","dp","greedy","id","off"),default="auto",
                     help="exact independent DP or bounded interacting heuristic; id preserves historical baseline")
    route = sub.add_parser("route",help="query nominal constrained routes in initial state")
    route.add_argument("input")
    route.add_argument("mission")
    route.add_argument("ship")
    route.add_argument("--algorithm",choices=methods,default="dijkstra")
    route.add_argument("--departure",type=int,default=0)
    route.add_argument("--min-reliability",type=float,default=0)
    route.add_argument("--weights",type=float,nargs=5,metavar=("DISTANCE","FUEL","TIME","RISK","RELIABILITY"))
    route.add_argument("--labels-per-node",type=int,default=32)
    route.add_argument("--max-expansions",type=int,default=10000)
    route.add_argument("--max-generated",type=int,default=50000)
    generator = sub.add_parser("generate", help="write a seeded dataset bundle")
    generator.add_argument("output")
    generator.add_argument("--size", choices=("small", "medium", "large", "extreme"), default="small")
    generator.add_argument("--seed", type=int, default=0)
    generator.add_argument("--topology", choices=("connected", "disconnected", "bottleneck"), default="connected")
    generator.add_argument("--shortages", action="store_true")
    generator.add_argument("--tight-deadlines", action="store_true")
    for name in ("validate", "inspect", "normalize"):
        command = sub.add_parser(name)
        command.add_argument("input")
        if name == "validate":
            command.add_argument("--kind", choices=("scenario", "result"), default="scenario")
        if name == "normalize":
            command.add_argument("output")
    args = parser.parse_args(argv)
    try:
        if args.command == "route":
            from dataclasses import asdict
            from .datasets import load_initial
            from .routing import RoutingGraph, RouteRequest, RouteProfile, Weights, SearchLimits, mission_profile
            from .validation import check
            scenario = load_initial(args.input) if Path(args.input).is_dir() else load(args.input)
            missions = {m.id:m for m in scenario.missions}
            ships = {s.id:s for s in scenario.spacecraft}
            check(args.mission in missions and args.ship in ships,"unknown mission or spacecraft ID")
            m,s = missions[args.mission],ships[args.ship]
            check(args.departure >= m.release_time,"mission is not released at query departure")
            resources = {r.id:r for r in scenario.resources}
            volume = sum(resources[r].cargo_volume*q for r,q in s.cargo.items())+resources[m.cargo_type].cargo_volume*m.cargo_amount
            profile = RouteProfile(Weights(*args.weights)) if args.weights is not None else mission_profile(m)
            request = RouteRequest(m.origin,m.destination,s,args.departure,m.deadline,volume,m.required_capabilities,
                                   args.min_reliability,profile)
            graph = RoutingGraph((v.id for v in scenario.locations),scenario.routes)
            kwargs = {"limits":SearchLimits(args.labels_per_node,args.max_expansions,args.max_generated)} if args.algorithm == "bounded" else {}
            result = getattr(graph,args.algorithm)(request,**kwargs)
            print(json.dumps({"complete":result.complete,"reason":result.reason,
                              "solutions":[s.as_dict() for s in result.solutions],"statistics":asdict(result.stats)},indent=2))
            return 0
        if args.command == "simulate":
            from dataclasses import replace
            from .datasets import load_initial, read_private_events
            from .simulation import Simulator
            bundle = Path(args.input).is_dir()
            scenario = load_initial(args.input) if bundle else load(args.input)
            if args.horizon is not None:
                scenario = replace(scenario, configuration=replace(scenario.configuration, horizon=args.horizon))
            simulator = Simulator(scenario, private_events=read_private_events(args.input) if bundle else None,
                                  outcome_seed=args.outcome_seed)
            from .planning import BaselinePlanner
            from .allocation import AllocationPolicy
            from .infrastructure import InfrastructurePolicy
            infrastructure = InfrastructurePolicy(method=args.infrastructure)
            policy = AllocationPolicy(horizon=args.planning_horizon if args.planning_horizon is not None
                                      else scenario.configuration.planning_horizon,
                                      reserve_minutes=args.reserve_minutes)
            if args.planning_horizon is not None:
                simulator.config = replace(simulator.config, planning_horizon=args.planning_horizon)
            if args.scheduler=="greedy":
                from .scheduling import GreedyScheduler, SchedulingLimits
                planner = GreedyScheduler(allocation=args.allocation=="flow",allocation_policy=policy,
                                          limits=SchedulingLimits(local_trials=args.local_trials),
                                          infrastructure_policy=infrastructure)
            else:
                planner = BaselinePlanner(routing=args.routing,allocation=args.allocation=="flow",allocation_policy=policy,
                                          infrastructure_policy=infrastructure)
            result = simulator.run(planner)
            save(result, args.output)
            print(f"Simulation complete: score={result.civilization_score:.3f}; "
                  f"completed={result.statistics['completed_missions'].value}; output={args.output}")
            return 0
        if args.command == "generate":
            from .datasets import DatasetConfig, generate
            manifest = generate(args.output, DatasetConfig.preset(args.size, seed=args.seed,
                                topology=args.topology, shortages=args.shortages,
                                tight_deadlines=args.tight_deadlines))
            print(json.dumps(manifest, indent=2))
            return 0
        model = Result if getattr(args, "kind", "scenario") == "result" else Scenario
        value = load(args.input, model)
        if args.command == "normalize":
            save(value, args.output)
            print(f"Wrote validated scenario to {args.output}")
        elif args.command == "inspect":
            graph = DynamicGraph((v.id for v in value.locations), value.routes)
            graph.assert_consistent()
            print(json.dumps({"schema_version": value.schema_version,
                              "locations": graph.node_count, "planets": value.planet_count,
                              "routes": graph.edge_count, "spacecraft": len(value.spacecraft),
                              "missions": len(value.missions), "private_events": len(value.events),
                              "graph_version": graph.version}, indent=2))
        else:
            print(f"Valid {model.__name__.lower()}: {args.input}")
        return 0
    except (ValidationError, OSError, UnicodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
