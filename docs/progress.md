# Phase plan and Phase 1 review

## Status

Phase 1 documentation and Phase 2 foundation completed 2026-11-16. Phases 3–13 are not started. Phase 2 supplies working Python models, schemas, CLI, graph, a small demonstration fixture, and tests. No dependency installation, evaluation datasets, or benchmark results exist. User authorization is required to begin the next phase.

## Phase 2 evidence

- Source: `chronos_nexus/` and `pyproject.toml`; no external runtime dependencies or optimization solvers.
- `python -m unittest discover -v`: 22 tests passed on Python 3.14.3.
- `python -m chronos_nexus inspect examples/minimal.json`: two locations, one planet, two directed arcs, one ship, one mission; consistency diagnostic passed.
- Validation and round-trip tests cover malformed fields, non-finite numbers, duplicate IDs/keys, counts, references, capacities, fleets, event payloads, rational distributions, output metrics, and graph changes.
- Corrected ambiguous integer travel multipliers to discrete rational multipliers so nontrivial mean-one distributions are possible. No official rule was changed.
- Remaining limitations: JSON decoding materializes records; model dictionaries require caller discipline; no planner snapshot boundary, operational feasibility validator, event execution, optimizer, or extreme-scale measurements yet. See schema guide for graph bounds and complexity.
- No Phase 3 generator was created. The minimal example is a Phase 2 schema/CLI fixture.

| Phase | Scope / completion evidence |
|---|---|
| 1 | Specification, architecture, complete inventories, assumptions, open questions |
| 2 | Python foundation, models, schemas, dynamic graph; field and graph tests |
| 3 | Seeded datasets at four scales, adversarial and tiny known-answer fixtures |
| 4 | Simulator, feasibility validation, baseline, all output schemas, metric hooks |
| 5 | Dijkstra/A*, multi-objective routes, dominance and bounded search |
| 6 | Shortage prediction, minimum-cost flow relaxation, proactive requests |
| 7 | Feasible ship/fleet scheduling, local search, tiny exact comparison |
| 8 | Infrastructure DP and scalable heuristic, all effects integrated |
| 9 | All 12 events, dependency repair, full-replan comparison |
| 10 | Student-reviewed original hybrid rules, implementation, ablations |
| 11 | Uncertainty, meta-selection, practical budget enforcement and fallback |
| 12 | Four-scale experiments, all metrics, comparisons, optimization and plots |
| 13 | Root README report, clean-install verification, final compliance audit |

Every implementation phase updates relevant traceability entries with actual file/test/result references and records limitations before stopping. Phase 10 requires student review of original rules before implementation. No phase is deemed successful solely because code exists.

## Consistency review

- Preserved professor brief without edits; documentation distinguishes P/U requirements from provisional mechanics.
- Covered 18 numbered requirements, seven input groups, every named field/category, 12 example events, ten outputs, 19 requested metrics, four dataset scales, both challenges, and all report/deliverable sections.
- Capacity is interval occupancy, not accidentally reused as flow per day; flow allocation is explicitly a relaxation and must be scheduled.
- Fuel debits, cargo transfers, destruction, overflow, and consumption have separate accounting; reservations are not physical movement.
- Indivisible one-ship missions are consistent with fleets coordinating multiple missions; splitting is not silently assumed.
- Inclusive deadlines and external-before-arrival ordering are explicit; no zero-time travel loops.
- Delay extends physical occupancy and invalidates later reservations rather than permitting overbooking.
- Energy impact is recorded once; startup discovery rewards require actual supplies; generated missions cannot inflate scored mission demand.
- Shortage integration includes exhaustion boundaries; repeated planning does not reset stock or fractional accumulation.
- Planner cannot access unrevealed events or outcome seeds. Recovery is only predictable when announced.
- Exactness is restricted to completed scalar routing, the flow formulation, and independent integer-cost DP; no integrated optimum is claimed.
- Budget checks and hard limits are distinguished; input exceeding memory is an explicit failure, not a claimed feasible computation.
- No performance, correctness tests, or originality results are claimed before implementation. Extreme-scale runs remain pending.

## Open issues and next step

Official wire format, evaluator, weights, time/memory limits, hardware, and several physical mechanics remain unspecified; see the formal specification's open questions. The chosen defaults permit implementation but should be reviewed when official details arrive. Scoring and mortality are especially model-sensitive and require sensitivity analysis. Source citations/proofs will be developed with each algorithm; Phase 1 contains no literature-based novelty claim.

Next authorized action, when requested: Phase 3 only. Read these documents and any new user instructions before building seeded generators and verification datasets.
