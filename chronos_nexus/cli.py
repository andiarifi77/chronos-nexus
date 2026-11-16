"""Phase 2 commands validate, summarize, and normalize scenario JSON."""

import argparse
import json
import sys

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
