# Requirement traceability

Entries below describe planned full-system evidence. **Phase 2 schema/graph evidence is implemented as recorded here; later operational and performance evidence remains pending.** Phase numbers refer to the approved 13-phase plan. The original brief remains authoritative. A=project assumption; P=professor requirement; U=user requirement. All inventories below are P unless explicitly marked A. Python is U.

## Phase 2 implementation evidence

| Coverage | Actual implementation | Verification/status |
|---|---|---|
| R01, graph portion R08; I01,I03 | [graph.py](../chronos_nexus/graph.py) | GraphTests: directions, parallel arcs, reciprocal pairs, atomic validation failure, stable IDs/versions, uint limits; extreme scale pending |
| R02, I02–I12 | [models.py](../chronos_nexus/models.py), [scenario.py](../chronos_nexus/scenario.py) | SchemaTests: constructors, inventories, cargo/fuel, fleet references, events, facility rates; simulation semantics pending |
| Input validation/serialization | [validation.py](../chronos_nexus/validation.py), [io.py](../chronos_nexus/io.py) | Round trips, counts, missing/unknown fields, nonfinite values, duplicates, bad references |
| E01–E12 payload definitions | Event model + chronological Scenario checks | All variant construction and future-reference tests; event execution pending Phase 9 |
| O01–O10, M01–M19 shapes | [output.py](../chronos_nexus/output.py) | Result round trip, complete metric keys and null reasons; actual plans/measurements pending |
| F01 partial: package/CLI/docs/tests | [pyproject.toml](../pyproject.toml), [CLI](../chronos_nexus/cli.py), [guide](schema.md) | CLI smoke tests; 22 total tests passed, Python 3.14.3; full system/clean-install audit pending |

All evidence tests: [test_foundation.py](../tests/test_foundation.py). Input example: [minimal.json](../examples/minimal.json). Algorithms, simulation, operational feasibility, budget enforcement, and generated evaluation datasets remain unimplemented. Representation is not claimed as fulfillment of the later behavioral requirements.

## Numbered requirements

| ID | Requirement | Phase | Planned evidence |
|---|---|---|---|
| R01 | Large weighted dynamic graph | 2,12 | Graph update tests and scale memory/time |
| R02 | All entities | 2,4 | Field inventories below, round trips |
| R03 | Efficient routes | 5,12 | Tiny exact answers and routing benchmarks |
| R04 | Distance/fuel/time/risk/reliability objectives | 1,5 | Mission-weight and Pareto tradeoff cases |
| R05 | Limited resource allocation | 6 | Conservation, competing-demand cases |
| R06 | Constrained mission scheduling | 7 | Independent feasibility checks |
| R07 | Budgeted construction | 8 | Budget checks and exact tiny subsets |
| R08 | Dynamic state changes | 9 | E01–E12 below |
| R09 | Invalid decision detection | 4,9 | Dependency invalidation tests |
| R10 | Affected-only recomputation | 9 | Retained-plan checks and full-replan comparison |
| R11 | Predictive prevention | 6,10 | 25-day example and proactive/reactive comparison |
| R12 | Uncertainty | 11 | Distribution validation and repeated seeded runs |
| R13 | Three distinct techniques | 5–8 | Shortest paths, flow, greedy, DP, local search |
| R14 | Student-designed/modifed algorithm | 10 | Reviewed design, pseudocode, contribution and ablations |
| R15 | Theoretical complexity | 5–13 | Every major algorithm's full analysis |
| R16 | Increasing datasets | 3,12 | D01–D04 raw results |
| R17 | Search reduction | 5–11 | Dominance/caps/caching and ablations |
| R18 | Time/memory budget | 1,11,12 | Limit outcomes, fallback, peak resident memory |

## Fields and input coverage

Each comma-separated field is an independently required schema/validation check. Phase 2 defines fields, Phase 4 enforces operational invariants, and later owner phases verify algorithmic use.

| ID | Entity/input | Required fields or concepts | Owner phases |
|---|---|---|---|
| I01 | Galaxy | planet count, route count, coordinates, routes, wormholes, directed/undirected graph | 2,3,5 |
| I02 | Locations | planets, colonies, stations, other locations; population, production, consumption, storage capacity, technology, defense, strategic importance, location | 2,4,6,8 |
| I03 | Route | distance, travel time, fuel consumption, risk, maximum capacity, reliability/failure probability, availability | 2,4,5,9,11 |
| I04 | Resource | type, production rate, consumption rate, storage limit, importance; food, water, energy, fuel, medicine, rare minerals, construction materials | 2,4,6 |
| I05 | Spacecraft | location, maximum cargo, maximum fuel, speed, current fuel, availability time, reliability, operating cost | 2,4,7,11 |
| I06 | Mission | origin, destination, cargo type, cargo amount, deadline, priority, importance, required capabilities | 2,4,7 |
| I07 | Infrastructure | cost, resource impact, population impact, energy impact, strategic value, construction time | 2,4,8 |
| I08 | Infrastructure categories | energy plant, farm, hospital, factory, defense system, research station, spaceport, mining facility | 2,8 |
| I09 | Event | event time, type, affected object, severity | 2,4,9 |
| I10 | Fleet/trade/hazard concepts | fleets, resource transport routes, wormholes, dynamic hazards | 2,7,9 |
| I11 | Scheduling decisions | assigned ship, departure time, route, cargo, priority, delay, prioritization of another mission | 7 |
| I12 | State-space components | current location, time, fuel, resources, spacecraft, active missions, population, risk, available routes | 2,4,5,7 |

Additional A fields: schema version, resource volume, essential flags, refueling capability, mission release time, graph versions, capability tags, random distributions, score scales, horizon, computational budgets, and explicit fleet membership. These resolve ambiguity; they are not quoted professor fields.

## Events and verification (Phase 9)

| ID | Professor example | Expected verification |
|---|---|---|
| E01 | Wormhole collapses | Prevent entry, invalidate dependent routes |
| E02 | Route unavailable | Retain unaffected plans, repair affected ones |
| E03 | Pirate blockade | Availability hazard with documented recovery |
| E04 | Ship destroyed | Loss ledger, mission failure, reservations released |
| E05 | Emergency medicine request | Reveal and prioritize feasible delivery |
| E06 | Production decreases 60% | Rate becomes 40% of prior rate; refresh forecast |
| E07 | New colony | Add fields/routes, no prior hidden access |
| E08 | Population increase | Recalculate consumption and shortages |
| E09 | Resource temporarily unavailable | Lock affected stock for use without deleting it; track continuing consumption shortage; recovery restores access |
| E10 | High-priority mission | Reconsider unstarted assignments |
| E11 | Route danger increases | Reevaluate costs and applicable plans |
| E12 | Mechanical failure | Disable/pause ship and propagate delays |

E09 locking semantics are A; production during lock still enters physical storage but cannot be used until recovery. Physical overflow still counts as waste. All other temporary-event recovery times follow the information boundary.

## Required outputs

| ID | Output | Owner / verification |
|---|---|---|
| O01 | Civilization plan | 4–11: versioned aggregate of validated decisions |
| O02 | Spacecraft assignments | 7: explicit ship/fleet member IDs |
| O03 | Resource allocation plan | 6,7: proposed, scheduled, unmet quantities distinct |
| O04 | Mission schedule | 7: departures, estimates, statuses, reasons |
| O05 | Route selections | 5,7: ordered edge IDs and costs |
| O06 | Construction decisions | 8: site, option, cost, start/completion |
| O07 | Predicted shortages | 6: resource/site, forecast time, assumptions |
| O08 | Replanning decisions | 9: event, invalidated/retained/repaired IDs, reason |
| O09 | Civilization score | 4,12: formula version and components |
| O10 | Detailed statistics | 4,12: all metrics below |

## Required metrics

Instrumentation begins Phase 4; complete experiments in Phase 12. All metrics include units and scope (call/run), including zeros. Not-yet-available measurements use null with a reason, never fabricated zero.

| ID | Metric | Definition / planned verification |
|---|---|---|
| M01 | Total civilization score | Specification A9, recompute from ledger |
| M02 | Population survival rate | 1 - deaths/admitted population; zero denominator convention documented |
| M03 | Resources delivered | Accepted quantities by type, including late deliveries separately |
| M04 | Resource shortages | Unserved consumption by type and shortage episode counts |
| M05 | Resource waste | Overflow/discarded quantities by type; destruction separately |
| M06 | Completed missions | On-time fully accepted deliveries, exogenous/generated separate |
| M07 | Failed missions | Deadline/destruction failure counts, no double counting |
| M08 | Distance travelled | Completed legs plus fraction traversed before interruption/destruction |
| M09 | Fuel consumed | Fuel actually burned at entry; losses tracked separately |
| M10 | Transport cost | Operating time cost plus fuel price, specification A9 |
| M11 | Total risk | Actual exposure integrated per ship, specification A9 |
| M12 | Graph nodes explored | Expanded states; additionally distinct node IDs, reopenings explicit |
| M13 | Candidate solutions evaluated | Full/partial candidate evaluations separately counted |
| M14 | States explored | Per algorithm state-definition counters; overlapping counters not blindly added |
| M15 | Search reduction percent | 100(1 - optimized states / comparable baseline states); null if baseline zero/unavailable; may be negative |
| M16 | Events handled | Applied external event count by type; internal events separate |
| M17 | Average replanning time | Sum repair-call wall time / repair calls; batch/event counts explicit; null if none |
| M18 | Total execution time | Monotonic wall clock over declared full-run boundary |
| M19 | Peak memory | Peak resident process memory including applicable children; measurement method recorded |

Additional objective components: resource security, economy, science, expansion, mission success, energy consumption, failure penalty, and computational cost are specified in A9 and must be reported separately. Partial-leg distance uses elapsed active traversal time / sampled total traversal time; paused time does not add distance.

## Datasets and evaluation

| ID | Planets | Routes | Missions | Phase / evidence |
|---|---:|---:|---:|---|
| D01 Small | 100 | 500 | 50 | 3,12 / seeded files and measured runs |
| D02 Medium | 1,000 | 10,000 | 500 | 3,12 / same |
| D03 Large | 10,000 | 100,000 | 5,000 | 3,12 / same |
| D04 Extreme | 100,000+ | 1,000,000+ | 50,000+ | 3,12 / actual attempt, disclose failures |

Counts are planets, not replacement counts of all location types; stations can add vertices. Record spacecraft/resource/event counts and topology. Hidden-instance tests vary structures and seeds. No tuning on test seeds or hidden event outcomes. Report hardware, versions, budgets, variability, infeasible scenarios, and worst-case behavior.

## Algorithm, challenge, and deliverable obligations

| ID | Obligation | Phase / evidence |
|---|---|---|
| A01 | >=3 meaningful techniques implemented directly | 5–8 / code and tests; Dijkstra/A* count as one family |
| A02 | Substantive student modification | 10 / reviewed rules, pseudocode, ablations |
| A03 | Best, average where meaningful, worst, space, measured costs | Each algorithm + 13 / analysis distinguishes theory and observations |
| A04 | Correctness or guarantees/assumptions/rationale/failure cases | Each algorithm + 13 / proof or explicit limitation |
| A05 | NP-hardness and exact-method impracticality | 1,7,8,13 / restricted cases and reduction explanations |
| A06 | Search reduction | 5–11 / pruning, caching, duplicate elimination, bounds and caps |
| A07 | Dynamic update structures and retained/recomputed decisions | 9,13 / indexes, propagation, complexity and experiments |
| A08 | Meta-optimization challenge | 11,12 / size, urgency, budget, uncertainty, state, quality selection versus fixed policies |
| A09 | Hybrid challenge | 10,12 / quality, runtime, memory, convergence, explored states |
| A10 | Competition readiness | 11–13 / unseen inputs, unknown futures, configurable evaluator and common budgets |
| F01 | Complete modular source, documentation, build/run instructions, tests | 2–13 / fresh-install verification; pending |
| F02 | Root README technical report | 13 / all sections listed below |
| F03 | Experimental evaluation | 12 / size, algorithms, scalability, events, repair, quality, worst cases, pruning |

README section inventory (each required): formal problem definition; assumptions; mathematical formulation; data structures; algorithm design; pseudocode; correctness analysis; complexity analysis; optimization techniques; search-space reduction; experimental methodology; results; graphs and tables; algorithm comparison; scalability analysis; limitations; conclusions. Each receives final evidence in Phase 13; current design material is in specification and architecture. Original brief's example algorithms (genetic algorithms, simulated annealing, etc.) are not all mandatory. Visualization is not a grading substitute for algorithmic evidence.
