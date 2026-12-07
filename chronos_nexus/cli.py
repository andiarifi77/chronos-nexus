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
    from time import perf_counter
    entered = perf_counter()
    parser = argparse.ArgumentParser(prog="chronos-nexus")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    replay = sub.add_parser("replay", help="record a small simulation as a standalone browser replay")
    replay.add_argument("input", help="scenario JSON or generated bundle directory")
    replay.add_argument("output", help="destination .html file")
    replay.add_argument("--scheduler", choices=("greedy", "hybrid", "adaptive"), default="greedy")
    replay.add_argument("--outcome-seed", type=int, default=0)
    replay.add_argument("--planner-seed", type=int, default=0)
    replay.add_argument("--open", action="store_true", help="open the finished replay in your browser")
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
    run.add_argument("--scheduler",choices=("greedy","baseline","hybrid","adaptive"),default="greedy")
    run.add_argument("--control-mode",choices=("adaptive","fixed"),default="adaptive")
    run.add_argument("--fixed-algorithm",choices=("fast","greedy","hybrid"),default="greedy")
    run.add_argument("--target-quality",type=float,default=75)
    run.add_argument("--planner-seed",type=int,default=0)
    run.add_argument("--uncertainty",choices=("aware","off"),help="adaptive defaults to aware; existing planners default to off")
    run.add_argument("--limits",choices=("process","cooperative"),default="process")
    run.add_argument("--run-seconds",type=float,help="whole-run ceiling including input and output; default 120")
    run.add_argument("--planning-seconds",type=float)
    run.add_argument("--memory-mib",type=float,help="whole-run memory ceiling; default 512 MiB")
    run.add_argument("--hybrid-trials",type=int,default=24)
    run.add_argument("--hybrid-ablation",choices=("none","prediction","reduction","joint","repair_order","adaptive"),default="none")
    run.add_argument("--local-trials",type=int,default=12)
    run.add_argument("--replanning",choices=("incremental","full"),default="incremental")
    run.add_argument("--path-reuse",choices=("off","bounds"),default="off")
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
    generator.add_argument("--event-seed",type=int,help="independent exogenous-event generation seed")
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
        if args.command == "replay":
            from .replay_export import export
            destination = export(args)
            print(f"Replay saved to {destination}")
            if args.open:
                import webbrowser
                if not webbrowser.open(destination.as_uri()):
                    print("Open the saved HTML file in your browser.")
            return 0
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
            from .supervisor import run as controlled_run
            report = controlled_run(vars(args),start=entered)
            score = "unavailable" if report["score"] is None else f"{report['score']:.3f}"
            print(f"Simulation {report['status']}: score={score}; output={args.output}; controls={args.output}.control.json")
            return 0 if report["status"]=="completed" else 3
        if args.command == "generate":
            from .datasets import DatasetConfig, generate
            manifest = generate(args.output, DatasetConfig.preset(args.size, seed=args.seed,
                                topology=args.topology, shortages=args.shortages,
                                tight_deadlines=args.tight_deadlines,event_seed=args.event_seed))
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
