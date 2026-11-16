# Chronos Nexus

Python design and analysis of algorithms project for autonomous interstellar civilization planning.

**Status: Phase 3 implemented and verified.** The Python package validates scenario/result JSON, serializes models, builds and updates a sparse dynamic graph, and generates reproducible datasets. Simulation and optimization are later phases; no optimizer performance claims are made.

## Run the code

Requires Python 3.11 or newer. No runtime or test dependencies beyond the standard library. From this folder:

```sh
python -m chronos_nexus validate examples/minimal.json
python -m chronos_nexus inspect examples/minimal.json
python -m chronos_nexus normalize examples/minimal.json normalized.json
python -m unittest discover -v
```

Optional installation: `python -m pip install .`, then use `chronos-nexus` in place of `python -m chronos_nexus`. Setuptools is the build dependency. Direct module execution requires no installation. See [schema and API guide](docs/schema.md) for commands, validation rules, and complexity/limitations.

## Implemented source

- [Domain models](chronos_nexus/models.py) and [cross-record validation](chronos_nexus/scenario.py).
- [Dynamic graph](chronos_nexus/graph.py): numeric columns, stable IDs, both adjacency directions, reciprocal undirected pairs, availability and versions.
- [JSON IO](chronos_nexus/io.py), [validation engine](chronos_nexus/validation.py), and [output schema](chronos_nexus/output.py).
- [CLI](chronos_nexus/cli.py), [example scenario](examples/minimal.json), and [foundation tests](tests/test_foundation.py).
- [Streaming dataset generators](chronos_nexus/datasets.py), [tiny known-answer fixtures](examples/oracles.json), and [generator/oracle tests](tests/test_datasets.py).

Verified on Python 3.14.3: 37 unittest tests pass, including generator determinism, topology, event/schema consistency, failure cleanup, and independent exhaustive checks of the tiny routing/flow/knapsack/scheduling answers. Package installation is optional and has not been exercised in a clean environment; that is a Phase 13 check. Phase 4 has not started.

## Generate evaluation datasets

```sh
python -m chronos_nexus generate datasets/small-42 --size small --seed 42
python -m chronos_nexus generate datasets/medium-hard --size medium --seed 43 --topology bottleneck --shortages --tight-deadlines
python -m chronos_nexus generate datasets/large-disconnected --size large --seed 44 --topology disconnected
python -m chronos_nexus generate datasets/extreme-45 --size extreme --seed 45
python -m chronos_nexus validate datasets/small-42/initial.json
```

The destination must not already exist. `datasets/` is git-ignored. Presets contain exactly 100/500/50, 1,000/10,000/500, 10,000/100,000/5,000, and 100,000/1,000,000/50,000 initial planets/routes/missions respectively. Ship counts are max(10, missions/3 rounded down), events max(24, missions/5 rounded down), and facilities max(16, planets/10 rounded down). All seven resources and eight infrastructure categories are represented. New colonies arrive in event payloads and do not inflate initial counts. Fleets are empty: ships are independently available. Python callers can use `DatasetConfig` for smaller custom cases (minimum four planets, one ship).

Each bundle contains:

- `initial.json`: valid Phase 2 scenario, with an empty event array and no seed metadata.
- `events.private.jsonl`: simulator-only future events, all 12 event categories cycled deterministically.
- `manifest.private.json`: generator version, configuration/seed, SHA-256 hashes, and byte counts. Evaluation-only metadata; do not expose its seed to a planner.

Use `datasets.load_initial(directory)` for initial state; it never opens private files. `read_private_events(directory)` is for the future simulator only. These are API/data boundaries, not OS security: Phase 4 must enforce the planner observation interface. Initial state is unchanged when only the number of future events changes, tested even with an unreadable private stream. Private streams can contain repeated disruptions; eventual simulation must handle redundant events explicitly.

Generation uses independent SHA-256-derived RNG streams for locations, routes, spacecraft, missions, and events. Generator version 1 plus configuration and Python version identify a reproducible run; identical runs on the tested runtime produce identical bytes. Changing seeds changes data. Directed ring backbones guarantee connectivity in `connected`; `disconnected` creates two separate strongly connected regions; `bottleneck` adds exactly two opposite capacity-one cross-region arcs. Extra parallel arcs stay inside regions. Every twentieth arc is a wormhole; distance is intentionally not a safe travel-time heuristic. Shortage mode sets alternating planets' essential production to zero and stock to five; tight mode sets initial mission deadlines to minute one. Infeasible missions are intentional stress cases, not invalid data.

The writer holds one record at a time and uses a fixed-size hashing buffer: auxiliary memory is O(1) in entity counts and time/disk are O(number of records), with bounded resources per record and ID length factors. Output is staged in a sibling temporary directory and renamed after completion; failed writes clean up staging. The Phase 2 JSON loader still materializes a whole scenario, so full validation of extreme data requires more memory than generation. Generator record constructors validate local fields; tests additionally load and cross-validate complete small/custom/medium bundles. Preset counts and topology are guaranteed by construction; extreme execution is not yet a measured result.

Phase 3 smoke measurement on the current Windows/Python 3.14.3 environment: medium seed 42, bottleneck + shortages + tight deadlines generated in 1.387 s; full initial-plus-events schema validation took 3.578 s. Counts: 1,000 planets, 10,000 routes, 500 missions, 100 events; data files total 3,575,968 bytes. This is a single generator check, not a solver benchmark or scalability claim. Phase 12 will record full hardware, repeated runs, and optimizer comparisons.

`examples/oracles.json` provides deliberately restricted tiny cases: shortest route cost 5, minimum flow cost 14, infrastructure value 9, scheduling importance 7, and resource exhaustion in 25 days. Tests enumerate simple paths, integer flows, project subsets, and job orders independently; the fixture explicitly states scheduling assumptions. These are reference subproblems, not precomputed answers to the full civilization problem.

## Phase 1 documents

- [Original professor brief](docs/professor-requirements.txt) — preserved verbatim.
- [Formal specification](docs/specification.md) — required behavior, provisional mechanics, formulation, scoring, and open questions.
- [Architecture and algorithm contracts](docs/architecture.md) — intended modules, information boundaries, guarantees, and validation.
- [Requirement traceability](docs/traceability.md) — exhaustive inventories and planned evidence; no implementation claims.
- [Phase plan and review](docs/progress.md) — phase boundaries, consistency review, and next step.

## Technical report development

The final report will live in this root README, as required. It will incorporate formal problem definition, assumptions, mathematical formulation, data structures, algorithm design and pseudocode, correctness and complexity analysis, optimization techniques, search-space reduction, experimental methodology, results, graphs and tables, comparisons, scalability, limitations, and conclusions. Supporting documents are working specifications, not a substitute for that final report.

Core optimization algorithms will be implemented in Python in later phases. External solvers may be optional verification references, not the submitted optimization engine. Proposed originality is not yet implemented or established. No global optimality or extreme-scale performance is claimed.
