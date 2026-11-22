# Chronos Nexus

Python design and analysis of algorithms project for autonomous interstellar civilization planning.

**Submission version 0.3.1.** Chronos Nexus integrates constrained routing, shortage prediction and allocation, spacecraft scheduling, infrastructure selection, dependency-directed repair, the Predictive Budgeted Repair hybrid, and reliability-aware adaptive planning. Independent integer-budget construction has an exact dynamic program. Interacting construction and scheduling use bounded heuristics. The [scale follow-up](#submission-scale-follow-up) reports the current implementation on the four professor datasets. The Phase 12 comparisons and Phase 13 installation audit below retain the measurements for their original revisions.

## Run the code

Requires Python 3.11 or newer. No runtime or test dependencies beyond the standard library. From this folder:

```sh
python -m chronos_nexus validate examples/minimal.json
python -m chronos_nexus inspect examples/minimal.json
python -m chronos_nexus normalize examples/minimal.json normalized.json
python -m chronos_nexus simulate examples/minimal.json simulation-result.json --horizon 60
python -m chronos_nexus route examples/minimal.json supply ship --algorithm astar
python -m chronos_nexus validate simulation-result.json --kind result
python -m unittest discover -v
```

Optional installation: `python -m pip install .`, then use `chronos-nexus` in place of `python -m chronos_nexus`. Setuptools is the build dependency. Direct module execution requires no installation. See [schema and API guide](docs/schema.md) for commands, validation rules, and complexity/limitations.

## Implemented source

- [Domain models](chronos_nexus/models.py) and [cross-record validation](chronos_nexus/scenario.py).
- [Dynamic graph](chronos_nexus/graph.py): numeric columns, stable IDs, both adjacency directions, reciprocal undirected pairs, availability and versions.
- [JSON IO](chronos_nexus/io.py), [validation engine](chronos_nexus/validation.py), and [output schema](chronos_nexus/output.py).
- [CLI](chronos_nexus/cli.py), [example scenario](examples/minimal.json), and [foundation tests](tests/test_foundation.py).
- [Streaming dataset generators](chronos_nexus/datasets.py), [tiny known-answer fixtures](examples/oracles.json), and [generator/oracle tests](tests/test_datasets.py).

Verified on Windows 11 / Python 3.14.3: **311 unittest tests pass against the installed 0.3.0 wheel in a fresh virtual environment**, including eleven final-submission regression tests. The runtime environment contains only pip and Chronos Nexus. See the [final verification](#phase-13-final-submission-audit) for installation evidence, new-seed inputs and resource-limit checks. Python 3.11+ is the declared compatibility range; other interpreter/platform combinations have not been verified here.

## Simulation and baseline

`simulate` accepts a scenario file or a generated bundle directory. For a bundle it reads private events inside the simulator, not inside the planner. `--horizon` overrides the simulation minutes; `--outcome-seed` controls simulator-only travel/failure draws (default zero). The output is a validated Result containing assignments/routes, allocations, mission outcomes, construction/refueling records, predicted shortages, generated transport requests, allocation demand snapshots, replanning records, score components, accounting, and all 19 required metric keys. An outcome of `completed` means the simulation finished, not that every mission succeeded.

```sh
python -m chronos_nexus simulate datasets/small-42 simulation-result.json --horizon 180 --outcome-seed 0
```

Implementation: [simulation.py](chronos_nexus/simulation.py), [accounting.py](chronos_nexus/accounting.py), [planning.py](chronos_nexus/planning.py), [simulation_metrics.py](chronos_nexus/simulation_metrics.py). The preserved baseline sorts revealed missions by priority, importance, deadline and ID, tries ships already at the origin, validates combined proposals, starts affordable infrastructure in ID order, and refuels eligible ships. Phase 6 adds forecasting/allocation to that baseline. Select it with `--scheduler baseline --infrastructure id`; add `--allocation off` for Phase 5 behavior or `--routing direct --allocation off` for the original direct-arc reference. The CLI now defaults to the Phase 7 greedy scheduler with Phase 8 infrastructure selection. Its timed path search additionally handles repositioning, loading, intermediate refueling, waiting and fleets. Coordinated members cannot be assigned independently.

Operational validation checks world version, timing, availability/deadlines, capabilities, indivisible cargo, fuel, stock, route continuity/availability, half-open capacity intervals, construction budget/materials, and refueling. Proposals are validated together before commit. The earlier baseline supports one outstanding assignment per ship; Phase 7 supports ordered job chains with explicit dependencies and timed fuel transfers. Future withdrawals reserve current supplies conservatively; future production or deliveries do not fund new withdrawals. Cancellation releases unstarted promises without changing physical stock. Execution rechecks physical availability, fuel, loading stock and occupancy. Delayed or paused ships retain occupancy; conflicting or dependent unstarted work is invalidated instead of overbooking. In-flight commitments continue after deadline failure, and accepted late cargo still counts as delivered resources.

Event processing: integrate the prior interval; apply external events/recoveries in stable ID order; process releases, arrivals and construction completions; expire deadlines; repair invalid dependencies and call the planner once; then execute committed departures. Arrivals exactly at deadlines succeed, while same-time destruction precedes arrival. Blocked routes prevent entry but do not teleport ships already travelling. Overlapping blocks remain until all blocking causes clear. Mechanical failures pause progress while retaining cargo and occupancy. Phase 9 replaces blanket cancellation with selective validation, downstream reservation release, and bounded reconsideration of opportunities; a full-replanning comparison mode remains available.

Inventory integration uses exact rational balances (fractional internal remainders; integer transfers). It splits at stock exhaustion, storage saturation, and the next integer death. Between boundaries production, consumption, shortage, overflow and mortality rates are constant. Population losses immediately change per-person consumption. Global conservation is checked exactly at run completion: initial + introduced + produced = remaining site stocks/cargo/tanks + consumed + materials + waste + destruction losses. Refueling is an internal stock-to-tank transfer; fuel burn and cargo/tank destruction are distinct. Negative facility rate adjustments that exceed remaining rates after intervening world changes are clamped at zero and reported in diagnostics. Effects begin only at construction completion.

Planner observations are detached snapshots containing revealed missions, observed world state, nominal commitments and reservations. They exclude event streams, future recoveries, RNG state/seeds, sampled durations, and actual future arrival timestamps. Snapshot dictionary mutation cannot alter physical state. Stale private arrival events are removed without waking the planner. This is an in-process API boundary for cooperating planners, not a sandbox against hostile code inspecting process memory/files.

Metric definitions: deliveries/shortages/waste are resource vectors; fuel burn is integer units; distance includes partial active legs; risk integrates route risk over occupied ship-minutes including repair pauses; transport cost includes operating time and fuel price. The provisional specification A9 score and its components are implemented. Search states include routing/scheduling labels and flow-search expansions; graph nodes explored includes routing, heuristic preprocessing, scheduling, allocation candidate exploration, and flow-network expansions. `routing_statistics`, `allocation_statistics` and `scheduling_statistics` separate these costs. The direct baseline with allocation disabled performs no graph search. Search reduction is null with a reason until a comparable unpruned run exists. Average replanning time includes all planning/validation calls. The legacy execution_seconds metric covers the simulation run; peak_memory_bytes is worker lifetime peak resident memory. Phase 11 adds separate inclusive runtime/control accounting and an adjacent .control.json file for CLI loading, child startup, output publication and supervisor costs. See the Phase 11 section for enforcement boundaries and budget-compliance flags.

Correctness argument: valid atomic proposals cannot overdraw shared initial promises; physical entry checks enforce capacity independently of estimates; each integration segment applies matching accounting debits/credits until the next rate boundary. Tests exercise these invariants with exact hand calculations, deliberate infeasible proposals, delays, event batches, interrupted travel, and identical observed histories with different private futures. The 60-minute minimal example completes one mission, burns 25 fuel units, travels 15 distance units, and produces a valid result (score approximately 74.821 under its consumption rules). Tiny generated runs execute all event categories and verify exact conservation. These are correctness checks, not scalability experiments.

Complexity: with B event batches, K total per-site stock/death integration segments and R resource types, accounting costs O(KR) rational operations; rational bit sizes also affect cost. Heap dispatch costs O(log H) per event for heap size H. Snapshot construction costs O(VR+E+S+M+I+A) per batch for sites, edges, ships, missions, infrastructure and commitments. Validation uses an interval endpoint sort per proposed leg, up to O(L A log A) for L legs and A existing/new reservations, plus model and resource checks. Baseline examines up to O(MSE) direct-arc candidates in the worst case, each with combined validation; best cases skip unavailable work but still build the snapshot. No distribution-free average-case bound is claimed. Memory includes world state, queued events, reservations and retained histories: O(VR+E+S+M+I+H+A), plus rational bit sizes. Phase 12 profiles this reference simulator; the remaining input-wide work limits large-scale execution.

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

Use `datasets.load_initial(directory)` for initial state; it never opens private files. `read_private_events(directory)` is simulator-only. These are API/data boundaries, not OS security: the implemented planner observation interface excludes private future events. Initial state is unchanged when only the number of future events changes, tested even with an unreadable private stream. The simulator handles repeated disruptions explicitly, including interruption/recovery sequences.

Generation uses independent SHA-256-derived RNG streams for locations, routes, spacecraft, missions, and events. Generator version 1 plus configuration and Python version identify a reproducible run; identical runs on the tested runtime produce identical bytes. Changing seeds changes data. Directed ring backbones guarantee connectivity in `connected`; `disconnected` creates two separate strongly connected regions; `bottleneck` adds exactly two opposite capacity-one cross-region arcs. Extra parallel arcs stay inside regions. Every twentieth arc is a wormhole; distance is intentionally not a safe travel-time heuristic. Shortage mode sets alternating planets' essential production to zero and stock to five; tight mode sets initial mission deadlines to minute one. Infeasible missions are intentional stress cases, not invalid data.

The writer holds one record at a time and uses a fixed-size hashing buffer: auxiliary memory is O(1) in entity counts and time/disk are O(number of records), with bounded resources per record and ID length factors. Output is staged in a sibling temporary directory and renamed after completion; failed writes clean up staging. The JSON loader still materializes a whole scenario, so full validation of extreme data requires more memory than generation. Generator record constructors validate local fields; tests additionally load and cross-validate complete small/custom/medium bundles. Preset counts and topology are guaranteed by construction. Phase 12 records an actual extreme-scale execution attempt and its memory-limit failure before a validated world was available.

Phase 3 smoke measurement on the current Windows/Python 3.14.3 environment: medium seed 42, bottleneck + shortages + tight deadlines generated in 1.387 s; full initial-plus-events schema validation took 3.578 s. Counts: 1,000 planets, 10,000 routes, 500 missions, 100 events; data files total 3,575,968 bytes. This is a single generator check, not a solver benchmark or scalability claim. The Phase 12 section records full hardware, repeated runs, and optimizer comparisons.

`examples/oracles.json` provides deliberately restricted tiny cases: shortest route cost 5, minimum flow cost 14, infrastructure value 9, scheduling importance 7, and resource exhaustion in 25 days. Tests enumerate simple paths, integer flows, project subsets, and job orders independently; the fixture explicitly states scheduling assumptions. These are reference subproblems, not precomputed answers to the full civilization problem.

## Phase 1 documents

- [Original professor brief](docs/professor-requirements.txt) — preserved verbatim.
- [Formal specification](docs/specification.md) — required behavior, provisional mechanics, formulation, scoring, and open questions.
- [Architecture and algorithm contracts](docs/architecture.md) — intended modules, information boundaries, guarantees, and validation.
- [Requirement traceability](docs/traceability.md) — exhaustive inventories and planned evidence; no implementation claims.
- [Phase plan and review](docs/progress.md) — phase boundaries, consistency review, and next step.

## Technical report: problem, assumptions and formulation

The [original professor brief](docs/professor-requirements.txt) defines an online civilization-management problem with incomplete future information. At each observed event batch, choose feasible transport, resource and construction actions that improve survival, resource security, development and mission service under time/memory limits. Future events and realized travel outcomes belong to the simulator. A feasible action can later miss its deadline after a disruption; feasibility is an execution invariant, not a guarantee against an unknown future.

This README is the final technical report. The earlier documents under `docs/` are historical working specifications and may contain obsolete progress statements. Detailed algorithm pseudocode, proofs and measurements follow in the numbered implementation sections. The final requirement audit and submission checks appear in [Phase 13](#phase-13-final-submission-audit).

### Established project assumptions

The brief leaves operational rules unspecified. The following are the implemented project rules, not claims about unpublished competition rules:

| Contract | Implemented rule |
|---|---|
| A1: units and representation | Integer minutes, transfers, population and construction credits; exact rational rates and internal stock remainders; finite decimal preferences/attributes. Directed multigraph with parallel arcs/wormholes. Opposite directions have independent capacities. Coordinates are descriptive. |
| A2: time | Integrate to the next event boundary; reveal external changes/recoveries; process arrivals/completions and mission releases; expire due work; repair/replan once; start committed actions. Stable IDs break ties. Arrival at a deadline succeeds; same-time destruction precedes arrival. |
| A3: resources/population | Per-resource storage, explicit overflow/unmet consumption, separate tanks/cargo/stock. Consumption follows population plus fixed facility demand. Essential-shortage mortality defaults to 0.01 per day, integrated at rate/stock/death boundaries; no implicit births. |
| A4: travel | Duration is `max(1, ceil(reference_minutes * sampled_multiplier / speed))`; fuel is per ship/edge entry. Refueling requires site capability, available stock and time. Capacity is simultaneous cargo-volume occupancy, minimum one unit per ship, over half-open intervals. Actual occupancy includes delays/pauses. |
| A5: missions/fleets | One indivisible mission per assigned ship; several missions may form a coordinated fleet operation with a common path and slowest-member speed. Individual capabilities, tanks and cargo capacity still apply. No mission splitting, en-route preemption or membership changes during traversal. Only unstarted assignments can be replaced. |
| A6: construction | Eight data-driven categories; cost/materials charged at start, effects at completion. Population additions occur once; production/consumption changes persist. Energy is represented once in its resource vector. No automatic revenue, prerequisites, slot limits or energy-triggered shutdown. Started projects remain fixed. |
| A7: uncertainty | Discrete rational travel multipliers have expectation one; absent distribution is deterministic. Independent route and spacecraft survival trials occur per traversal. Risk exposure is separate from failure probability. Keyed outcome streams are private; recovery times and sampled arrivals are not planner inputs. |
| A8: optimization scope | Exact constrained routing requires complete search; exact flow is a selected single-resource relaxation; exact knapsack requires independent fixed values and an integer budget. Coupled allocation, fleet transport, construction and online repair remain heuristics. |
| A9: evaluation | The fixed local score below uses declared positive unit scales. Generated relief requests do not increase the exogenous mission reward denominator. The official competition score has not been supplied. |
| A10: compute | Defaults: 120 seconds whole run, ten seconds per planning call, 512 MiB and a 10% output reserve. The configured scenario/CLI ceilings combine by minimum. Cooperative checks, OS commitment/address-space containment, sampled RSS and inclusive wall-time accounting have distinct scopes. |

A block prevents new route entry but does not teleport a travelling ship. Mechanical failure pauses an active ship and preserves occupancy; an unknown recovery is not replaced by an invented ETA. Destruction records cargo/tank losses. Late cargo can replenish a destination but cannot restore mission success. Pending work due beyond the observed horizon is not prematurely failed. Population mortality accumulates the integral of `population * maximum essential unmet fraction * mortality_per_day / 1440`, removes whole persons and carries the fractional remainder; consumption updates immediately after a death. Category names alone create no infrastructure effect.

### Integrated mathematical formulation

At time t, let the revealed graph be `G_t=(V_t,E_t)`, resources R, ships S, missions M and candidate facilities J. The public state contains physical inventories `x[v,r]`, reserved quantities, population/rates, ship locations/tanks/cargo, live jobs, route occupancy, construction commitments, revealed changes and known probability laws. A policy maps that observation and remaining computational budget to a proposal; it cannot depend on unrevealed event outcomes.

Decision variables include `a[m,s] ∈ {0,1}`, mission paths and departure times, loading/refueling operations, and construction starts `y[j] ∈ {0,1}`. Let `z[m]` indicate complete accepted delivery by the deadline. The conceptual objective is to maximize the defined civilization score over the horizon, with local measured utility additionally penalizing computation. The implementation decomposes this problem; it does not solve this full stochastic formulation exactly or evaluate an expectation by reading the private event tape.

```text
sum_s a[m,s] <= 1                                      indivisible assignment
z[m] = 1 only if all cargo is accepted at destination by deadline[m]
release[m] <= load_start[m] < load_end[m] <= final_arrival[m]
ship operations respect location, availability, capability and predecessor order
0 <= tank[s,k] <= tank_capacity[s]
tank_after_edge[s,k] = tank_before_edge[s,k] - fuel[edge]
tank_after_refuel[s,k] = tank_before_refuel[s,k] + withdrawn_fuel
sum_r cargo_volume[r] * cargo[s,r] <= cargo_capacity[s]
sum_{s occupying e at t} max(1, loaded_volume[s,t]) <= capacity[e,t]
0 <= x[v,r,t] <= storage[v,r]
sum_{j started} construction_cost[j] <= initial_credit_budget
```

Each interval's site balance is production + accepted arrivals − actual consumption − loading − refueling − construction materials − overflow. Unserved consumption is accumulated separately; it never becomes negative inventory. Shared reservation ledgers prevent two proposals from promising the same present stock or route capacity. Nominal validation checks the combined proposal after releasing the entire cancelled downstream closure in detached state. Execution rechecks actual constraints when starting each operation. Future production/arrivals do not fund new present-stock reservations. Construction effects enter both simulation and forecasts at completion, clipped by the planning/evaluation horizon.

For each resource, the exact global accounting invariant is:

```text
initial + externally_introduced + produced
  = remaining_site_stock + remaining_cargo + remaining_tank_fuel
    + consumed + construction_materials + waste + destruction_losses
```

Tank fuel contributes only to the fuel resource. Transfers between sites, cargo and tanks cancel globally; burned fuel is consumption. This equation is asserted using rationals, not approximate floating-point equality. The flow and knapsack formulations below are explicitly restricted subproblems of this integrated model.

### Exact local scoring contract and weight rationale

Let `clip(v)=min(1,max(0,v))`. All normalization targets are positive scenario metadata fixed before policy comparisons. Resource-weighted totals sum `quantity[r] * importance[r] / resource_units[r]`. Mission weights are `priority * importance`; Phase 13 multiplies and sums these decimal weights as rationals before converting bounded fractions to output floats, preventing overflow/underflow from corrupting normalized ratios.

| Symbol | Definition through the observed time |
|---|---|
| S | `1 - deaths / population_ever_admitted`; one when no population was admitted. Admissions include initial population, revealed additions and facility additions. |
| U | `1 - weighted_shortage / weighted_requested_consumption`; one when weighted demand is zero. |
| E | Clipped positive increase in economically weighted resource-production capacity from its initial value, divided by the fixed economy target. |
| K | Clipped positive increase in summed technology from its initial value, divided by the science target. |
| X | Fraction of discovered colonies receiving their nonempty declared startup bundle in cumulative accepted deliveries; zero with no discoveries. Discovery alone earns nothing. |
| H | Weighted on-time completion fraction of revealed exogenous missions whose deadlines are due by the observed time; one for a zero-weight cohort. |
| F | Weighted failed fraction of that same due exogenous cohort; zero for a zero-weight cohort. Generated proactive missions remain in operational statistics but not this reward denominator. |

```text
Q = 0.35 S + 0.25 U + 0.10 E + 0.10 K + 0.05 X + 0.15 H
CivilizationScore = 100 * [Q
    - 0.05 clip(transport_credits / cost_target)
    - 0.03 clip(weighted_waste / waste_target)
    - 0.05 F
    - 0.04 clip(risk_exposure / risk_target)
    - 0.03 clip(consumed_energy / energy_target)]
LocalUtility = CivilizationScore
    - 2 min(elapsed_seconds / allowed_seconds, 2)
    - 2 min(measured_memory_bytes / allowed_bytes, 2)
```

Transport credits include operating cost during actual travel/repair pauses and fuel burned times the fixed fuel price. Risk is route risk × occupied minutes × spacecraft count. Survival and resource security receive 60% of quality because preventing essential shortages is central to the brief; the remaining weights keep development and service visible. Bounded penalties prevent one unbounded unit scale from overwhelming every benefit. These are explicit project choices, not empirically optimal weights. Earlier sensitivity/ablation studies concern hybrid rules, not proof that these civilization coefficients are best. Official coefficients would require a versioned evaluation change, with consistent remeasurement. Negative scores are allowed; satisfying a resource budget is reported separately and cannot be bought by accepting a utility penalty.

### Data structures and end-to-end algorithm

| Structure | Role and update cost |
|---|---|
| Stable-ID maps, outgoing/incoming adjacency | Resolve entities and traverse directed multigraphs. Hash lookup is expected O(1); the compact graph also stores numeric edge columns and versions. The simulator retains immutable route records, so compact storage alone does not describe total memory. |
| Event min-heap | Stable timestamp/priority/ID dispatch; O(log queue_size) push/pop. Stale generation tokens make cancelled actions inert. |
| Rational stock ledger and available-to-promise maps | Separate physical balances, holds and resource flows; stock integration splits at exhaustion, saturation, rate changes and deaths. |
| Route interval reservations | Joint half-open capacity checks; sorting endpoints prevents independent overbooking. Actual occupancy is checked again on entry. |
| Residual adjacency with paired reverse arcs | Integral min-cost flow, cancellation/reassignment and reduced-cost shortest paths. |
| DP value row plus choice rows | Exact integer-credit knapsack with recoverable selections; O(nB) choice storage, not a falsely claimed O(B) reconstruction. |
| Forward/reverse dependency maps and predecessor links | Locate decisions affected by routes, ships, fleets, sites, inventory, promises and reservations; traverse downstream closure without replaying every unrelated job. |
| Bounded label heaps, signatures, caches and traces | Dominance/duplicate elimination, safe lower bounds, limited neighborhoods and best-so-far retention; caps limit search, not total input/history memory. |

```text
load and validate the world inside declared process containment
initialize exact accounting, event heap, dependency indexes and feasible checkpoint
while the horizon is not reached and whole-run allowance permits:
    integrate to the next observed batch; apply changes and completed operations
    find affected decisions through reverse indexes and downstream dependencies
    release invalid unstarted holds atomically; retain feasible unaffected work
    publish a detached observation without private future outcomes
    establish and validate a fallback containing fixed active commitments
    choose algorithm/effort from size, urgency, uncertainty, quality gap and budget
    forecast bounded shortages and known completion/promise effects
    select construction; solve reduced per-resource flow with one shared capacity ledger
    reconcile requests with fuel/capacity/capability/occupancy-feasible timed jobs
    spend bounded improvement effort on detached schedule/allocation/construction trials
    validate improvements; commit only a feasible incumbent, otherwise the fallback
    execute eligible operations with physical checks; checkpoint consistent state
publish complete or explicitly partial results, all 19 statistics and control sidecar
```

The standard techniques are constrained Dijkstra/A*/Pareto labels, successive shortest augmenting paths, 0/1 dynamic programming, greedy construction, local improvement and dependency-driven repair. Their core implementations are our Python code, not external solver calls. The project-specific contribution is **Predictive Budgeted Repair (PBR)**: the documented shortage/urgency/scarcity ranking, bounded candidate admission, urgency-based repair order, joint construction/allocation/transport neighborhoods, and gain-per-time distribution of improvement effort. The Phase 10 section specifies every rule and its ablations. The adaptive controller is a transparent heuristic portfolio. Neither is claimed to be new to the research literature, globally optimal or universally better; saved experiments include ties and regressions.

### Computational difficulty and scope of guarantees

Independent budgeted development already contains 0/1 knapsack: give each facility a fixed independent benefit/cost and eliminate every other interaction. Mission selection also contains budgeted reward selection on a star: one ship must return to the depot before loading another delivery, and a dominant-reward late-released depot mission forces the final return. Scale each leg duration by more than the total possible loading overhead; the horizon then encodes the knapsack budget and mission weights encode item values. Thus exact integrated mission selection is NP-hard even before fleets and changing inventories. Numeric-budget DP is pseudo-polynomial because B can be exponentially large in its binary encoding. These distinctions follow the standard [pseudo-polynomial analysis](https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/mit6_006s20_lec18.pdf) and [reduction framework](https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/fda666a4db1dc65b3d71be08115502bd_MIT6_006S20_lec19.pdf); the application reductions here are our formulation.

Scalar nonnegative shortest paths and the specified single-resource flow subproblem remain exactly solvable when search completes. Fuel/deadline constrained labels and Pareto frontiers can grow exponentially. Candidate caps, limited donor choices, non-exhaustive refill choices and bounded local neighborhoods are heuristic reductions and can exclude useful solutions. Feasibility validation and transactional rollback are the guarantee; approximation ratios and complete integrated optimality are not. Algorithm-specific correctness arguments and best/average-where-meaningful/worst/space bounds follow below, with an audit summary in Phase 13.

## Phase 5: constrained multi-objective routing

Source: [routing.py](chronos_nexus/routing.py), [shared reservations](chronos_nexus/reservations.py), [routing tests](tests/test_routing.py). No external graph/search/optimization library is used.

```sh
python -m chronos_nexus route examples/minimal.json supply ship --algorithm dijkstra
python -m chronos_nexus route examples/minimal.json supply ship --algorithm astar --min-reliability 0.95
python -m chronos_nexus route examples/minimal.json supply ship --algorithm pareto --weights 1 3 1 1 2
python -m chronos_nexus route examples/minimal.json supply ship --algorithm bounded --labels-per-node 16 --max-expansions 2000 --max-generated 10000
python -m chronos_nexus simulate examples/minimal.json simulation-result.json --scheduler baseline --horizon 60 --routing astar
```

`route` accepts a scenario or bundle and queries initial-state routes for the named mission and ship. It does not expose future events or certify origin inventory/scheduling feasibility; the independent operational validator performs those checks during simulation. Output includes feasible routes, raw objectives, scalar costs, arrival times, probability of success, counters, and `complete`. No route with `complete=false` is **not** evidence of infeasibility. With `simulate --scheduler baseline`, `--routing` accepts `direct`, `dijkstra` (default), `astar`, `pareto`, or `bounded`. Bounded baseline simulation uses default limits of 32 active labels per node, 10,000 forward expansions and 50,000 generated feasible labels per query. Python callers can pass `BaselinePlanner("bounded", limits=SearchLimits(...))` and per-mission `profiles={mission_id: RouteProfile(...)}`. CLI `--weights` order is distance, fuel, time, risk, reliability.

### Model and normalization

Each edge adds `(distance, fuel, nominal_minutes, risk * nominal_minutes, -log(edge_reliability) - log(ship_reliability))`. Ship reliability applies once per traversal. Path cost is `sum(weight[i] * path_vector[i] / scale[i])`. Scales are fixed positive reference units, default `(100,100,60,60,1)`, identical for every candidate in a query; they never depend on the candidate set. The baseline gives medicine weights `(0.1,0.2,5,3,5)` and other cargo `(1,3,1,1,2)` as explicit configurable policies. All weights are nonnegative; all-zero weights are legal and yield arbitrary feasible cost ties. Risk exposure and failure probability remain distinct objectives.

Requests constrain ship location/availability/capabilities, total loaded cargo volume (including existing cargo), current fuel, inclusive deadline, route availability/capacity, and optional minimum success probability. Empty ships still occupy one capacity unit. Nominal per-leg duration is `max(1, ceil(reference_minutes / speed))`, computed with rational arithmetic consistently with the simulator. Reservations use half-open intervals and are checked for every leg, including accepted assignments from the same planning call. Paths cannot refuel or explicitly wait at intermediate nodes in this phase; positive-duration cycles are permitted when needed to reach a later reservation window. Unknown future changes and sampled travel times are excluded.

Decimal distances, risks, weights and scales are converted to rational values; logarithms are evaluated in floating point once per edge and then accumulated as exact fractions of those represented values. Thus no tolerance-based dominance silently removes nearby labels. Optimality statements refer to this numerical cost model, not infinitely precise real logarithms. Minimum probability constraints and reported probability use exact rational products of declared decimal reliabilities. Separate logarithms prevent underflow from multiplying tiny probabilities before taking a log; converting a tiny final probability to a displayed float can still round to zero.

### Algorithms and pseudocode

All searches retain labels containing location, objective vector, cost, parent and entering edge. Dijkstra orders the heap by accumulated cost; A* orders it by cost plus the proved bound below. Multiple labels are necessary: the cheapest arrival may leave insufficient fuel/time for the suffix. Scalar dominance requires no greater cost, fuel consumed or elapsed time, and no smaller success probability when a hard probability constraint applies. Pareto dominance requires componentwise no-greater objective values, plus probability compatibility when constrained. With reservations, dominance additionally requires **equal arrival time**; an earlier arrival cannot replace a later one when explicit waiting is unavailable. Equal labels keep one representative route, not every equivalent path.

```text
prepare eligible edges, vectors and optional lower bounds
insert zero-cost origin label
while heap is nonempty and limits permit:
    pop best active label; count expansion
    if target: stop scalar search, or retain Pareto outcome
    for each outgoing edge:
        extend vector, fuel/time/probability and reservation interval
        reject infeasible extensions
        discard labels dominated by a compatible existing label
        deactivate labels dominated by this extension
        bounded only: discard worst-cost excess labels at this node
        enqueue surviving label; retain any discovered target incumbent
remove globally dominated target outcomes and reconstruct paths
```

Exact Pareto search exhausts its feasible label queue. The bounded variant uses the same feasibility/dominance rules plus per-node caps and global forward-expansion/generated-label caps. It returns discovered feasible incumbents even if a cap stops the search before their expansion. Any cap-induced discard or unfinished search sets `complete=false`; no approximation ratio, optimality, or full-frontier guarantee is claimed. The generated-label cap bounds retained search records, including stale heap entries/parent chains; preprocessing still requires the graph and reservations and is outside the forward expansion cap. These are search-work limits, not full process time/memory enforcement.

### Correctness and the A* bound

Let `hops(v)` be the minimum number of arcs from v to the destination, found by our reverse BFS over the eligible snapshot, including wormholes. Let `c_min` be the smallest nonnegative scalar edge cost in that snapshot. Define `h(v)=hops(v)*c_min`. Every feasible suffix has at least that many arcs, each costing at least `c_min`, so h never exceeds suffix cost. For every usable edge `(u,v)`, `hops(u)<=1+hops(v)` and `c_min<=cost(u,v)`, hence `h(u)<=cost(u,v)+h(v)`: the bound is consistent. Nodes unreachable in this relaxed graph cannot have a feasible suffix. Removing fuel, deadline, probability and reservation restrictions for the bound only enlarges the feasible suffix set. Wormholes are actual arcs, so no geometric assumption is needed. When `c_min=0`, h becomes zero; explicit `heuristic="zero"` is also supported. Unproved user heuristics are rejected.

Extension costs are nonnegative. Compatible dominance preserves every feasible suffix and cannot worsen its scalar/objective result. Dijkstra/A* therefore return a minimum-cost feasible route when the target is popped. Exact Pareto search preserves representatives of all nondominated objective vectors in this model. Positive integer durations and a finite deadline bound walk length; without time-sensitive reservations, dominated cycles are eliminated earlier. These guarantees do not imply a globally optimal mission schedule or safety under future disruptions. Routing snapshots are rebuilt after observation changes; old snapshots intentionally remain old and must not be reused as current-world answers.

### Complexity and measurements

Let V/E denote snapshot nodes/edges, G generated feasible labels, X edge-extension attempts, L the largest compatible-label bucket, A the largest reservation list for one edge, and Z total reconstructed output path length. Preparation is O(V+E); reverse-hop preprocessing is O(V+E). Label search uses O(X*(L + A log A) + G log G) operations; Pareto final-frontier filtering can add O(G²), and reconstruction O(Z). Memory is O(V+E+reservations+G+Z). Rational arithmetic bit sizes add cost beyond these operation counts. The usual single-label Dijkstra bound does **not** describe the general constrained implementation: constrained routing and Pareto frontiers can require exponentially many labels. Best case after graph construction is the origin-equals-target answer with constant search work (plus request/reservation validation); other queries pay edge preparation even if few labels expand. Average costs depend on graph/constraint distributions and are measured rather than asserted universally. Bounded search substitutes its explicit G/expansion limits and active-label cap L, while graph preprocessing and output still consume memory/time.

Tests compare exact answers against independently enumerated simple paths on 20 seeded tiny multigraphs and deadline-bounded walks for reservation cases. Dedicated cases cover unreachable vertices, parallel edges, zero costs/cycles, wormholes, fuel/time tradeoffs, reliable versus risky paths, capability/capacity constraints, safe A* fallback, bounded-search loss, and multi-leg simulation. A routing-only counterexample confirms a one-label cap can lose the only fuel-feasible route; the result correctly reports incompleteness.

Local Python 3.14.3 smoke comparison: 10 nodes, 17 arcs, direct edge of distance 2 and eight two-edge alternatives of distance 21; distance-only cost, same request, median of nine queries including per-query preparation but excluding graph construction:

| Method | Cost | Forward expansions | Heuristic nodes | Generated labels | Median ms | Complete |
|---|---:|---:|---:|---:|---:|---|
| Dijkstra | 2 | 10 | 0 | 18 | 1.368 | yes |
| A* | 2 | 2 | 10 | 10 | 1.156 | yes |
| Pareto | 2 | 10 | 0 | 18 | 1.302 | yes |
| Bounded, four-expansion cap | 2 | 4 | 10 | 12 | 1.166 | no |

The graph construction is reproduced in `test_astar_accounts_for_preprocessing`. A* reduces forward expansions here but performs extra heuristic work; this is not a general performance advantage or a large-scale benchmark. The Phase 5 16-planet/64-route generated 60-minute bounded simulation completed with exact resource conservation, four route queries and three explicitly incomplete searches; it completed zero deliveries within that short horizon. Full comparative quality/scalability experiments appear in Phase 12 below.

## Phase 6: shortage prediction and resource allocation

Source: [prediction.py](chronos_nexus/prediction.py), [flow.py](chronos_nexus/flow.py), [allocation.py](chronos_nexus/allocation.py), [tests](tests/test_allocation.py). Standard library only; no external graph or optimization solver.

```sh
python -m chronos_nexus simulate examples/minimal.json result.json --scheduler baseline --horizon 60 --allocation flow --planning-horizon 60 --reserve-minutes 60
python -m chronos_nexus simulate examples/minimal.json baseline.json --scheduler baseline --horizon 60 --allocation off
python -m unittest tests.test_allocation -v
```

Flow allocation is enabled by default. Python callers select the Phase 6 integration with `BaselinePlanner(allocation=True, allocation_policy=AllocationPolicy(...))`; constructing `BaselinePlanner()` retains the earlier routing baseline, and `Simulator.run()` without a planner retains the Phase 6 default. The CLI uses the Phase 7 scheduler unless `--scheduler baseline` is supplied. `predict(observation, horizon, reserve_minutes=60)` and `allocate(observation, projections, policy)` are independently callable. Horizons and reserve durations are minutes. The CLI planning horizon overrides the scenario value; otherwise `configuration.planning_horizon` applies. A Python policy can shorten it. Forecasts stop at the earlier of the planning-window end and simulation end. One rolling public wakeup per planning window permits action even without external events; the queue does not preallocate every wakeup.

### Forecast model and reserves

Forecasts use exact rational physical balances, observed production/consumption, unstarted outbound reservations at their nominal departure times, and confirmed incoming assignments at nominal arrival times. Available-to-promise stock remains separate from physical stock; a reservation is withdrawn once. In-flight cargo has already left its origin. Disabled ships and overdue nominal arrivals have unknown ETAs and receive no invented arrival time. Private events, sampled travel durations, recovery times and RNG state remain inaccessible.

Between known transfers and construction completions, integrate `stock += (production - consumption) * elapsed`, clipping at zero/storage capacity and accumulating unmet consumption/overflow. Unavailable inventory cannot serve consumption. Phase 8 adds known completion effects; other population/rate changes and mortality feedback remain omitted. With no transfers or rate changes and consumption greater than production, exhaustion is `now + stock / (consumption - production)`. The professor's 10,000 units, 300/day production and 700/day consumption yield exactly **25 days = 36,000 minutes**. An exhaustion boundary can coincide with a just-in-time arrival without positive unmet consumption. JSON times round down for conservative request deadlines; the Python projection retains the exact fraction. `None` means no exhaustion within this bounded forecast, not unlimited security.

Exportable integer stock is bounded by both present available-to-promise inventory and the minimum projected physical stock, less a buffer of `reserve_minutes * maximum known consumption in the window` and quantities required by unassigned outgoing missions. Without pending construction this equals the observed consumption rate. Defaults retain 60 minutes of consumption in addition to coverage through the forecast window. Future production or arrivals cannot create present exportable stock. Receiving allowance is capacity minus the maximum projected stock across the window, rounded down. This conservative allowance prevents projected overflow for deliveries anywhere within the window, but can exclude useful timed replenishments.

Unassigned incoming missions are not physical deliveries. Their quantities, and all still-live promises with unknown or out-of-window ETAs, suppress duplicate requests. Known assignments are counted once. An infeasible old promise can therefore defer replacement until expiry; its shortage remains reported. Generated pending requests are rechecked for donor reserves, destination need and receiving allowance before scheduling. Changes after commitment remain subject to the simulator's existing physical execution checks.

### Exact subproblem and shared capacity

For one resource on a selected static graph, let `s_i` be exportable supply, `d_j` uncovered integer demand, `h_j` receiving allowance, and `a_i = min(s_i, floor(predicted overflow_i))` the portion of surplus exposed to a waste penalty. Choose integral route flows `x_e`, exported quantities `y_i`, satisfied demand `z_j`, unmet demand `u_j`, retained quantities `k_i`, and waste-proxy quantities `w_i`:

```text
minimize  sum_e c_e*x_e + sum_j penalty_j*u_j + waste_penalty*sum_i w_i
subject to:
    outgoing_flow(v) - incoming_flow(v) = exported(v) - satisfied(v)
    y_i + k_i + w_i = s_i;       0 <= k_i <= s_i-a_i; 0 <= w_i <= a_i
    z_j + u_j = d_j;            0 <= z_j <= min(d_j,h_j)
    0 <= x_e <= floor(residual_volume_e / resource_unit_volume)
```

All quantities are nonnegative integers. `penalty_j = 1000 * resource.importance` by default. The default per-resource-unit edge cost is `unit_volume * [distance + fuel + reference_minutes + 10*(risk*reference_minutes + 1-reliability)]`. These fixed coefficients define an explicit transport/risk proxy; they are not realized spacecraft credits or exact path failure probabilities. The waste coefficient defaults to one. The waste term prices retention of overflow-exposed surplus; it does not discard physical inventory, and omits unavoidable overflow independent of the selected exports. `AllocationPolicy` exposes these coefficients.

The reduction injects total supply plus total demand, with explicit dummy shortage and retention arcs. Separate demand nodes prevent dummy shortage flow from travelling to another receiver. Holding and waste arcs originate at separate supplier nodes. Dummy supply makes the network feasible even when all real routes are missing. `AllocationResult.objective` is the exact optimum of these selected subproblems; physical accounting remains the simulator's responsibility.

For every route, start with its capacity minus the greater of current physical occupancy and peak nominal reserved occupancy over the window. Resources are processed deterministically: essential first, then decreasing importance, then ID. After each solve, debit `unit_volume * edge_flow` from the **same** residual ledger. Consequently different resources and different paths cannot each consume the original full capacity. This represents one conservative wave of traffic and ignores temporal capacity reuse. Integer division leaves unusable volume remainders available for later, smaller resource units.

This is an exact single-resource network subproblem inside a heuristic multi-resource policy. It relaxes ship identity, fixed per-trip cost, fuel, speed, availability, capabilities, timing and indivisible missions. Conservative reserves, capacity envelopes and candidate restrictions also exclude feasible transports, so its objective is not a general lower bound on the full civilization problem. Resource ordering can sacrifice global quality; no multi-commodity optimality or approximation ratio is claimed.

### Algorithm, execution and guarantees

```text
schedule existing missions/construction/refueling with the current baseline
project the remaining state and collect uncovered needs and protected surpluses
for each resource in priority order:
    reduce candidate graph; build supply/demand/holding/shortage network
    while required flow remains:
        Dijkstra on residual arcs using reduced costs and node potentials
        update potentials; augment by the integral bottleneck; update reverse arcs
    debit shared route volume; decompose real flow into donor/receiver paths
split requests using ready-ship cargo sizes, subject to the request cap
route and schedule requests with the existing scheduler
validate all original and new actions together, then register requests atomically
```

The solver implements successive shortest augmenting paths. Nonnegative input costs permit zero initial potentials; reverse arcs support cancellation and reassignment of earlier choices. Updating potentials with all reachable shortest distances preserves nonnegative reduced costs. Augmenting on a shortest residual path preserves minimum cost for the achieved flow; integral capacities give integral augmentations and termination. At the required total flow, the dummy construction and flow conservation establish the stated optimum. Tests include a case where the optimum requires reversing an earlier assignment.

Flow paths become requests, not executable routes. The scheduler can choose another path and jointly enforces cargo volume, shared time intervals, fuel, capabilities, ship availability and deadlines. A new request's deadline is the floored exhaustion time, or the forecast end for an already active shortage. The preserved Phase 6 baseline bounds requests by ready ships and policy limits and does not reposition or coordinate fleets. Phase 7 extends execution and admits new requests only with an executable job. Failed/expired requests may be replaced; live pending requests and in-flight promises suppress duplicates. Generated requests are excluded from the exogenous mission-success/failure score denominator, while completed/failed mission counts still include them.

`plan.transport_requests` records generated mission definitions. `predicted_shortages` includes each forecast's `generated_at`. `allocation_demands` records forecast demand, quantities covered by existing promises, relaxed flow, requested cargo, actually scheduled cargo, and `unmet = demand - scheduled`. Coverage by an unscheduled/late promise does not erase reported unmet demand. These are timestamped snapshots, **not additive resource totals**; realized shortages and delivered cargo remain in `accounting` and the required statistics. Scheduling a delivery does not guarantee its success under subsequent disruption.

### Reduction, complexity and validation

Default candidate limits are 32 demand sites, 32 suppliers, 256 reverse-search settled nodes, 2,048 retained arcs per resource, and 64 new requests per call. Reverse multi-source Dijkstra favors corridors reaching urgent receivers; supplier selection favors larger surpluses, and retained arcs favor lower proxy cost. Omitted candidates set a diagnostic/counter. Missing flow after reduction is not proof of physical infeasibility. These limits bound the optimization network, not input scanning, routing, history retention, or whole-process memory/time.

For V sites, R resources, M observed missions and K promise transfers, forecasting uses O(VR + M + K log K) rational operations and O(VR + M + K) space. Min/max bounds give conservative reserve/storage protection under the declared fixed-rate model: changing initial inventory by q changes a clipped future balance by at most q. Dynamic rate/population changes invalidate that guarantee and trigger a fresh observation.

For a flow network with N nodes, A arcs and U augmentations, cost is O(N+A + U(N+A) log(N+A)) rational operations and O(N+A) auxiliary space, including the lazy heap and reverse arcs. U is at most the requested integer flow, so this implementation has a numeric, potentially pseudo-polynomial worst-case bound. Zero requested flow needs only input/network construction. Average performance depends on capacities and graph structure; no distribution-free bound is asserted. Decomposing P positive-flow paths costs O(P(N+A)), with P bounded by the arcs and terminal quantities exhausted during decomposition. Rational bit sizes add arithmetic cost.

Candidate preprocessing still scans the input graph. A conservative per-resource bound is O((V+E) log(V+E) + E log L + V log D) for reverse search, retaining at most L arcs and D demands; snapshot/index memory remains O(VR+E+M+K). The existing scheduler's routing/validation cost is additional. Retaining forecast/report snapshots can add O(BVR) output/history space over B planning calls. Phases 11–12 below document implemented budget controls, profiling and failed scale targets.

The 37 new tests include 40 seeded small networks checked against exhaustive integral flows, 12 transportation instances checked by exhaustive assignment enumeration, the known flow cost 14, residual reassignment, rational costs, disconnected graphs, insufficient supply, risk/waste tradeoffs, different resource volumes sharing a bottleneck, reserves after simultaneous construction, storage, duplicate suppression, public wakeups, private-future independence, and exact simulator conservation.

Local Python 3.14.3 smoke comparison uses `tests.test_allocation.famine()`: 30 minutes, donor food 100, receiver food 20, consumption one/minute, one deterministic ten-minute ship trip, no external missions. Median of nine runs, simulator execution scope (excluding construction/loading/serialization):

| Policy | Food delivered | Food shortage | Transport credits | Score | Median ms |
|---|---:|---:|---:|---:|---:|
| Baseline, allocation off | 0 | 10 | 0 | 66.667 | 2.050 |
| Flow, zero extra reserve | 10 | 0 | 35 | 74.821 | 10.618 |

A separate 66-node, 1,088-arc transportation network (32 suppliers/receivers, ten units each, complete bipartite arcs of capacity five, `Random(606).randrange(1,51)` costs) sent 320 units at cost 960 in 64 augmentations and 4,224 expansions; median of nine solver calls was 313.050 ms. A 16-planet/64-route seed-606 generated shortage scenario also ran for 360 simulated minutes with events, bounded routing and exact conservation, producing 21 requests with zero rejected proposals. These small checks establish behavior and expose overhead; they are not scalability, global-quality or competition-budget claims. Full comparisons appear in Phase 12 below.

## Phase 7: mission scheduling

Source: [scheduler](chronos_nexus/scheduling.py), [independent replay validator](chronos_nexus/schedule_validation.py), [physical execution](chronos_nexus/schedule_execution.py), [tiny exact reference](chronos_nexus/schedule_reference.py), and [tests](tests/test_scheduling.py).

```sh
python -m chronos_nexus simulate examples/minimal.json scheduled.json --horizon 60 --scheduler greedy --local-trials 12
python -m chronos_nexus simulate examples/minimal.json greedy-only.json --horizon 60 --scheduler greedy --local-trials 0
python -m chronos_nexus simulate examples/minimal.json baseline.json --horizon 60 --scheduler baseline --allocation off --routing dijkstra
python -m chronos_nexus validate scheduled.json --kind result
python -m unittest tests.test_scheduling -v
```

The CLI defaults to `--scheduler greedy`. Python callers use `Simulator(scenario).run(GreedyScheduler(...))`. `GreedyScheduler(allocation=False)` isolates scheduling from proactive allocation. `--routing` selects the earlier baseline router; Phase 7 uses its own bounded search over time, fuel and refueling actions. `SchedulingLimits` exposes the candidate and search limits described below. Existing Python baseline APIs remain available for comparisons.

### Operational model

Each `ScheduledJob` names its member ships, maps whole mission IDs to individual ships, lists ordered `ScheduleStep` records, and declares predecessor job IDs. Steps are repositioning/loaded travel, loading, or refueling; gaps between steps represent waiting. A ship can have several consecutive jobs, with its preceding location, fuel, availability and carried cargo propagated forward. Assignment summaries describe the loaded delivery portion; `plan.jobs` also exposes the preparation steps. Job timestamps are nominal plans. Replanning records identify invalidated, retained and replacement missions; cancelled jobs that never started are excluded from the final job list.

The specification does not set a loading rate. The explicit project assumption is one minute per operation, configurable through positive `configuration.loading_minutes`. Loading debits source stock at its start and occupies all participating ships until completion. Refueling transfers declared quantities from a refueling site's stock to each member's tank and takes `configuration.refueling_minutes`; it can occur before departure or between route legs. Cargo fuel and tank fuel remain separate. Movement and loading respect mission release, ship availability, cargo volume, capabilities and inclusive delivery deadlines. There is no mission splitting or en-route preemption. Once the first preparation step starts, the entire operation is active and cannot be replaced by the planner.

Non-coordinated groups use individual ships. A coordinated operation includes every declared fleet member, with a common path, departure and slowest-member speed. Each member receives at most one whole mission per operation; compatible missions must share origin and destination. Every member's cargo capacity and fuel tank are checked separately. Occupancy sums `max(1, member cargo volume)`, so an empty accompanying member still consumes capacity. Ships are not substituted during travel. Under uncertainty, members draw independent travel multipliers and survival outcomes; surviving original members synchronize to the longest sampled leg duration. A mechanical pause holds the surviving group and its occupancy. Destruction loses only that member's cargo/tank contents; survivors continue together, without recruiting replacements. A damaged fleet cannot subsequently be scheduled as independent surviving members.

The Phase 7 measurements below used affordable infrastructure in ID order. Phase 8 now supplies the default CLI/greedy-scheduler construction policy; `--infrastructure id` retains that earlier comparison policy. Construction/material commitments are included before spacecraft scheduling and forecasting. Known completion effects are now included in inventory projections and validation; unexpected population/rate changes can still invalidate nominal assumptions.

### Greedy construction and bounded improvement

The scheduling objective is lexicographic: maximize the sum of `mission.priority * mission.importance` over whole scheduled missions; then maximize mission count; then minimize nominal operating cost plus fuel units; then minimize summed job completion times. This is a scheduling utility, distinct from the complete civilization score. Initial mission order is decreasing priority, decreasing importance, increasing deadline, then ID.

```text
detach the observation and release replaceable pending chains in that copy
account for existing construction commitments and protected resource reserves
forecast needs; obtain bounded allocation candidates without registering missions
greedy(order):
    for each unscheduled mission in order:
        consider eligible individual ships and complete coordinated fleets
        find repositioning steps, loading, and a feasible loaded route/refueling path
        independently replay the candidate together with all accepted jobs
        retain the candidate serving most weight, then finishing earliest
        propagate ship state, resource promises, occupancy and predecessor links
incumbent = greedy(priority order)
for each permitted adjacent swap or move-to-front order:
    rebuild on detached state; independently validate
    replace incumbent only for a strict lexicographic improvement
keep existing pending commitments on an overall utility tie
admit new proactive missions only when the chosen jobs execute them
validate cancellation closure, additions and other actions together; commit atomically
```

The Phase 7 path search orders labels by arrival time, then nominal operating/fuel cost, then remaining fuel; Phase 9 adds the configurable risk preference described below. Labels retain location, time, per-member fuel, resource withdrawals and their latest times, and the step prefix. Travel may wait until a conflicting half-open reservation ends. Refueling considers full-tank and next-edge-deficit amounts, so the heuristic does not enumerate every possible refill amount. Reverse shortest travel times, relaxing refueling time and reservations, safely prune states whose remaining nominal travel alone misses the deadline. These bounds include wormholes and cannot assume geometric distance. Graph indexes are shared within a planning call; at most 16 bound tables are retained and are discarded at the next observation by default. Phase 9 optionally reuses verified bound tables across observations.

Defaults consider at most 64 missions and 32 ship/fleet units, 1,500 expanded and 4,000 generated states per path query, and 12 alternative mission orders. Allocation candidates also fit the remaining mission-candidate budget. These caps and greedy fleet partitions can miss feasible or better schedules. Local improvement searches a bounded neighborhood of the initial order, not all orders; there is no approximation ratio or local/global optimality claim. Stock, capability, capacity and deadline rejection is distinct from exhausting a search limit. `scheduling_statistics` reports candidates, search/preprocessing work, truncations, improvement trials, accepted moves and rollbacks.

Phase 7 reconciles allocation before creating new missions: a relaxed flow quantity becomes a registered proactive request only if the selected, validated schedule can execute the whole request. Ships may reposition to its donor. Remaining quantities are reported as unmet; they do not create repeated deadlines for unschedulable new missions. Existing pending requests and in-flight promises continue to suppress duplicates. New request sizing defines separate atomic missions from allocation proposals; it never divides an existing mission. Generated missions remain excluded from the exogenous success/failure score denominator.

### Validation, atomic replacement and correctness

The replay validator does not call the scheduler's path search. It reconstructs ship position/time, fuel, cargo and fleet membership, checks each step's duration and continuity, checks capabilities and whole mission quantities, and combines all shared route intervals. It independently replays nominal receiving storage, rejecting new deliveries that would overflow. Withdrawals share one conservative ledger: current available stock must cover all new quantities plus consumption through the latest relevant withdrawal, including retained future commitments. Production and incoming deliveries are not credited as funding. This prevents an early new job from spending a later retained job's consumption buffer.

For replacement, compute the transitive closure of dependent unstarted jobs. Only a detached view releases their inventory and route reservations. Validate the complete replacement against the retained commitments first; any error leaves physical stock, statuses, pending jobs and reservations unchanged. On success, release the entire closure and install new reservations in the same simulator submission. Active jobs cannot be roots of a cancellation. Generation tokens make old start/completion events inert after replacement. Delayed preparation or travel invalidates dependent unstarted work when the delay becomes observable; private sampled arrival times are not disclosed in advance. Phase 9 adds reverse dependency indexes and selective external-event repair, described below.

Inductively, each accepted job starts from the previous accepted ship state, preserves individual fuel/cargo bounds, and adds only jointly feasible stock and occupancy promises. The replay check establishes nominal feasibility of the complete accepted schedule under its fixed observed-state assumptions. Physical execution separately checks loading/refueling stock and route entry, retains actual occupancy during delays/pauses, and records losses, overflow and late deliveries in the exact conservation ledger. An invalid or non-improving local trial cannot alter the incumbent because all trial state is detached. These arguments establish feasibility and rollback behavior, not future success under disruptions or optimal scheduling quality.

### Exact reference and complexity

`exact_schedule(observation, max_states=500000)` independently enumerates mission orders, ship choices, integer waits, finite route walks, loading and every integer refuel amount. It maintains its own per-minute occupancy and stock calculations and never calls the heuristic path search or operational validator. Complete results optimize the same scheduling utility. The supported reference domain is explicit: at most four sites, four missions, two ships, twelve remaining minutes, tank capacities at most six, static production/consumption rates of zero, no construction, no coordinated fleets, and no existing busy ships/reservations. It evaluates nominal travel. Unsupported inputs are rejected. Reaching the state cap returns the best feasible incumbent with `complete=false`, not a claimed optimum.

For M candidate missions, U ship/fleet units and I local trials, construction evaluates O((I+1)MU) job candidates, including a constant number of fleet-partition variants. Each candidate uses up to two bounded path queries plus full replay; endpoint matching and fleet packing add up to O(MF) work per candidate for largest fleet size F. With X expanded labels, maximum out-degree delta, Q generated labels, D retained path length, K withdrawal keys and A existing reservations, a conservative path-query bound is O(X*delta*(F + K + A² log(A+2)) + Q*(D+K+log(Q+2))), plus graph/bound preparation. The A² term accounts for trying reservation-end departure times and sorting intervals for each trial. A reverse-bound computation is O((V+E) log(V+E)); cache reuse avoids rebuilding it for identical relaxed queries. These are arithmetic-operation counts; rational bit sizes add cost.

For L total candidate steps, replay costs include O(VR+E+S+M), resource-event sorting, and O(L*(A+L) log(A+L+2)) occupancy checking. Dependency closure itself is O(J+D_p) for J pending jobs and D_p predecessor links, followed by reservation filtering and inventory reconstruction. Capped optimization does not remove these input-wide costs. Search storage is O(VR+E+CV + Q*(D+K+F) + A+L+IM), for at most C=16 cached bounds, in addition to retained simulation/output histories. Immutable inventory records are shared between trial ledgers; only withdrawal counters are copied, and construction retains only its best candidate state.

Best-case scheduling still scans the observation and validates an empty plan; a path already at its destination needs constant search work after preparation. Worst-case work is governed by the explicit candidate/state caps and the replay costs above. Average behavior depends on routes, deadlines, fleet sizes and contention; measurements replace a distribution-free average claim. General scheduling includes routing/assignment and selection subproblems and is NP-hard. The tiny reference has exponential order/path growth: a conservative bound sums `P(M,k) * S^k * B^(kH)` over scheduled job counts k, with B possible minute/action branches and H the tiny horizon, plus state-copy/check costs. Its caps are essential for practical use. Phase 11 below supplies process containment and explains its enforcement boundaries.

### Measured quality and tests

All 34 new tests pass. They cover loading and availability, impossible routes/capabilities/cargo, repositioning, intermediate refueling, joint resource use, shared occupancy and waiting, storage, mission chains, fleet membership/partitions/individual limits, member loss and pauses, atomic replacement and stale events, downstream invalidation, reserve protection, local-search rollback, proactive admission, conservation and output round trips. Ten seeded tiny cases additionally compare the heuristic with complete exhaustive reference results; reference schedules are then checked by the independent replay validator.

Local Python 3.14.3 measurements below use the fixtures in `tests/test_scheduling.py`, with allocation disabled and medians of nine planning/reference calls, excluding simulator construction and serialization. The priority fixture has one ship, a weight-five long mission and two weight-three short missions: serving both short missions yields the exact optimum six. The repositioning fixture has one mission starting away from the ship. The baseline retains its earlier instantaneous-loading contract; adding the configured loading minute does not change its feasible mission set in these fixtures.

| Method | Priority value / optimum | Median ms | Reposition value / optimum | Median ms |
|---|---:|---:|---:|---:|
| Earlier baseline | 5 / 6 | 0.925 | 0 / 1 | 0.167 |
| Greedy, no local trials | 5 / 6 | 6.719 | 1 / 1 | 4.865 |
| Greedy, up to six local trials | 6 / 6 | 23.675 | 1 / 1 | 4.883 |
| Independent exact reference | 6 / 6 | 77.753 | 1 / 1 | 4.041 |

The complete reference explored 2,674 states for the priority fixture and 113 for repositioning. In ten additional `Random(707)` two-mission/two-ship cases with five-minute horizons, the earlier baseline achieved mean value/optimum 0.8405 and worst 0.5. Greedy and greedy with two local trials both achieved 1.0 on all ten. These small results demonstrate both an improvement opportunity and cases where local search adds no quality; they do not establish general superiority or an approximation bound.

A seed-707 generated shortage run used 16 planets, 64 routes, eight initial missions, six ships, twelve events, four facility candidates, a 360-minute simulation and 120-minute planning window. Limits were 24 mission candidates, eight units, 300 expanded/900 generated path states and two local trials. It completed in 20.888 simulation seconds, admitted ten proactive requests, retained/executed sixteen jobs and completed fourteen missions, with exact conservation, valid output and zero rejected proposals. It reported 87 incomplete path searches and no accepted local improvements. This is a smoke measurement, not a scalability or computational-budget guarantee.

## Phase 8: infrastructure

Source: [portfolio valuation and selection](chronos_nexus/infrastructure.py), [integer knapsack algorithms](chronos_nexus/knapsack.py), [completion effects](chronos_nexus/construction.py), and [tests](tests/test_infrastructure.py).

```sh
python -m chronos_nexus simulate examples/minimal.json infrastructure-result.json --horizon 60 --infrastructure auto
python -m chronos_nexus simulate DATASET_FOLDER greedy-builds.json --infrastructure greedy --planning-horizon 10080
python -m chronos_nexus validate infrastructure-result.json --kind result
python -m unittest tests.test_infrastructure -v
```

The CLI defaults to `--infrastructure auto`: independent cases use DP within its cell limit; interacting or larger cases use the heuristic. `dp` requires independence and sufficient DP cells, returning an error otherwise. `greedy` explicitly requests the heuristic; `id` preserves the earlier affordable-ID-order policy; `off` starts no projects. Python exposes `InfrastructurePolicy(method="auto", max_dp_cells=2000000, max_candidates=256, local_trials=96, window=12)`, accepted by both `BaselinePlanner` and `GreedyScheduler`. `GreedyScheduler()` defaults to this policy. Explicit `BaselinePlanner()` and `Simulator.run()` without a planner retain their historical baseline defaults for comparisons; use `Simulator(scenario).run(GreedyScheduler())` for the integrated policies.

### Facility semantics and accounting

All eight professor-listed categories are supported: energy plants, farms, hospitals, factories, defense systems, research stations, spaceports, and mining facilities. Category names classify data; their declared vectors and effects determine behavior. They do not imply extra production, healing, combat rules, or prerequisites absent from the approved specification.

Every project has an integer credit cost, positive integer construction duration, resource production/consumption vectors, population impact, and strategic value. Optional material quantities, technology/defense increments and refueling enablement use the same completion machinery. Energy is the `energy` component of the canonical vectors, counted once. Costs and materials leave the shared budget/inventory at start. Started work is irreversible; no refund, ongoing credit income, construction slots or recurring construction charges are assumed.

All facilities completing at a location at the same minute form one batch. Sum their population and vector deltas before checking/applying rates, so facility IDs cannot change the result. Original per-person demand coefficients remain fixed; facility consumption deltas are additive fixed adjustments. Thus population growth changes baseline demand without scaling earlier fixed facility adjustments. Originally unpopulated locations retain fixed baseline demand. Demand cannot become negative; population losses floor effective demand at zero. If intervening events invalidate a pending rate reduction, completion clamps it and reports a diagnostic. Prospective portfolios reject negative rates in chronological completion order, including already-started work. Unrelated invalidated work at another site does not block new construction.

Population, technology, defense, strategic importance and refueling availability change only on completion. A completion at the simulation horizon updates the final state but contributes no production during earlier intervals. An unfinished project has spent credits/materials but supplies no effects. Strategic value increments observable site strategic importance and the construction objective; the approved CivilizationScore weights are unchanged. Results expose `construction_spent`, `construction_remaining`, `completed_facilities` and `final_strategic_importance` in score components, plus the material conservation ledger.

Observations expose public completion times and the consumption basis, never private future disruptions. Forecasts include these completions along with nominal confirmed deliveries and reserved withdrawals. Construction selection, spacecraft validation and execution share budget/material accounting. The stock validator integrates known demand changes through future withdrawals without using future production or incoming deliveries to fund them. The receiving validator includes construction effects when checking delivery overflow. A new spaceport becomes available to route planning after its completion is observed. These changes integrate infrastructure with the existing scheduler; they do not add Phase 9 event-repair optimization.

### Horizon-adjusted development objective

Let `H = min(simulation_end, now + planning_horizon)` and `D = H-now`. Only unstarted, individually affordable projects completing strictly before H are selection candidates. There is no arbitrary shortening of their costs or durations. The optimizer chooses starts now, not future start times. Materials are removed now. Per-site rational projection integrates production and demand between known deliveries, withdrawals and completions, clipping inventory at zero/storage capacity and recording unmet demand and waste. It assumes nominal observed promises and population plus declared facility admissions; it excludes mortality feedback and unknown events. Existing construction is part of the reference projection, so its promised benefit is not sold again.

For portfolio S, the declared development proxy is the change from building nothing new:

```text
resource utility = sum_r importance[r]/score_scales.resource_units[r]
                         * (ending_stock[r] - 10*unmet[r] - waste[r])
asset utility    = sum_new_projects max(0,H-completion)/D
                         * (population_impact + technology_delta + defense_delta + strategic_value)
port utility     = 5 * fraction of the window with refueling available
value(S)         = change in resource utility + asset utility + change in port utility
```

The shortage weight ten prioritizes service over equal quantities left in storage; waste has unit penalty. Asset effects have unit weights and are averaged over active time, favoring earlier completion. Refueling is counted once per site, even with multiple spaceports. Increased population also increases projected demand, so its net value can be negative. Resource weights use declared unit scales; decimal input weights are converted through their decimal strings into Fractions. Currency costs are never scaled or rounded. This is an explicit nominal development proxy, not an exact maximization of the full civilization score, a valuation of hidden future events, or a joint optimum with spacecraft scheduling.

### Exact restricted dynamic programming

The standalone `exact_knapsack(items, budget)` API accepts an iterable of `Item(id, cost, value)` and solves independent 0/1 projects with nonnegative integer costs/budget and fixed integer or Fraction values. Floats, booleans and fractional costs/budgets are rejected. Positive zero-cost items are included once; nonpositive values and individually unaffordable items cannot improve this restricted model and are omitted. Tighten the array capacity exactly to `B' = min(B, sum(eligible positive costs))`; this is not rounding. A request exceeding the cell cap fails before allocating the table.

```text
values[0..B'] = 0
for each positive-cost project i:
    choice[i][0..B'] = false
    for b from B' down to cost[i]:
        if values[b-cost[i]] + value[i] > values[b]:
            values[b] = values[b-cost[i]] + value[i]
            choice[i][b] = true
choose the smallest b attaining values[B']
walk the choice rows backwards to recover projects; add positive free projects
```

Descending capacities prevent reuse. By induction, after item i each entry is the best feasible value using the first i items. The two possibilities are omitting i or taking it with the preceding row at `b-cost[i]`; the choice rows preserve that reconstruction even after later updates. The result therefore has no repeated projects and attains the restricted optimum. Credit ties favor minimum spending.

Integrated DP requires a conservative independence certificate: at each site at most one candidate changes resources, materials, population or refueling; any other candidates at that site have only additive technology/defense/strategy effects. The site's existing completion/withdrawal commitments must also be nominally feasible. Sites then have independent material/rate/storage constraints and fixed local values; only credits couple decisions. Multiple interacting resource projects at one site use the heuristic even if a more sophisticated proof might certify a particular instance. An explicit `dp` request never quietly falls back. Exactness covers eligible starts now under this valuation and certificate, not future investment opportunities or the whole simulation.

### Greedy selection and bounded improvement

Evaluate individual horizon values, rank free items first and then decreasing value/cost, and keep at most 256 candidates for heuristic search. Ties use value and ID. Every scanned input project is still valued before this reduction. Build a portfolio by accepting only jointly feasible, strictly improving additions; compare with the best feasible singleton. Then try additions of one or two outsiders, optionally removing one selected project. The neighborhood uses at most twelve outsiders and twelve removal candidates and evaluates at most 96 trials. After an accepted move, rebuild the neighborhood with the remaining trial budget. Individually nonpositive or infeasible candidates can remain in an interacting search, allowing a bounded pair trial to discover complementary effects. Candidate reduction can still discard such a pair.

Each trial recomputes joint site effects, shared materials and rates on detached state. It replaces the incumbent only after feasibility and strict utility improvement; rejected trials cannot spend credits, materials or alter the incumbent. The complete chosen actions undergo independent operational validation with the spacecraft plan before an atomic simulator submission. There is no approximation ratio, exhaustive-neighborhood or global-optimality claim for interacting portfolios. The heuristic may prefer construction that reduces available mission supplies; transport quality is conditional on those construction decisions.

`plan.infrastructure_decisions` records the method, exactness flag, eligible candidate count, omitted count, selected IDs, credits, proxy value and reason for each accepted planning snapshot. Report values are floating-point presentations of rational internal calculations. Reports are snapshots, not additive benefit totals. `infrastructure_statistics` separates eligible candidates, DP cells or greedy score calls, bounded trials, improvements, omissions, and method calls; attempts discarded during schedule comparison remain part of measured work.

### Complexity, validation and measurements

For n independent items and numeric capacity B', DP uses O(nB') transition operations, O(B') rational values, and O(nB') choice bytes plus row overhead. Input processing costs O(n), including free items. Empty/free-only cases avoid a budget-sized table; no selected items takes O(n), while deterministic sorting of selected IDs adds up to O(n log n), including in free-only cases. The total bound is O(n+nB'+n log n), pseudo-polynomial in credit magnitude, not polynomial in its bit length. Fraction numerator/denominator sizes add arithmetic cost. The two-million-cell cap bounds DP work/storage rather than the entire process.

Valuation also matters. With R resources at a site, K existing transfers/completions/withdrawals there, and q proposed projects there, a conservative site-evaluation bound is O(R(K+q+1) log(K+q+2)) rational operations, including sorting and completion replay. For at most q affected sites, let T(q) bound their summed replay costs plus grouping/cost checks. Initial preparation scans inventories, projects and public commitments; individual valuation costs O(n*T(1)). For C retained heuristic candidates and I allowed trials, search costs O(C log C + (C+I)*(C+T(C))). The quadratic part includes repeated subset cost sums; C defaults to 256 and I to 96. Site-value caching helps repeated trials but does not improve this worst-case claim. At most 512 cached site/subset keys are retained per planning call, each with at most C IDs and one scalar value. Additional storage includes the observation indexes, retained candidates, and one replay timeline of size O(R(K+C+1)); caches do not survive the planning call. Known completion batches add corresponding rate events to prediction/receiving checks. Best cases have no eligible projects; average behavior depends on effects and contention and is measured rather than assigned a distribution-free bound. Phase 11 below supplies whole-run budget controls, including input and output costs.

Phase 8 added 31 tests, bringing the suite to 186 at that milestone. Eighty seeded tiny knapsacks compare exact DP with exhaustive rational-valued subsets; twenty independent facility cases compare horizon-adjusted values against exhaustive subsets; twenty interacting portfolios check feasibility/value against exhaustive subset upper bounds without claiming heuristic optimality. Tests also cover free projects, strict cost types, reconstruction, DP caps, bounded improvement and rollback, all eight categories, energy accounting, shared materials, consumption reserves, budget exhaustion, simultaneous and ordered completions, population demand, storage overflow before deliveries, incomplete construction, duplicate suppression, event-invalidated reductions, exact conservation and result JSON round trips.

Local Python 3.14.3 measurements below use five solver-only runs per case, reporting median milliseconds, excluding valuation/simulation/serialization. Inputs are `Random(808+n)` with n items, integer costs `randrange(1,41)`, rational values `Fraction(randrange(1,101), randrange(1,5))`, and budget 400. DP processes n*401 cells; these are independent declared-value cases.

| Projects | Exact optimum | DP ms | Greedy, no trials: value / ms | Greedy, 96 trials: value / ms |
|---|---:|---:|---:|---:|
| 32 | 805.500 | 20.167 | 804.167 / 2.046 | 804.167 / 1.922 |
| 128 | 1783.167 | 86.135 | 1783.167 / 2.685 | 1783.167 / 3.532 |
| 512 | 3268.917 | 288.484 | 3268.917 / 12.954 | 3268.917 / 15.598 |

Timing variation explains the small reversed timings in the first row. The bounded neighborhood does not improve these samples. In the tested budget-ten counterexample `(cost,value) = (6,13),(5,10),(5,10)`, density plus best singleton returns 13; bounded replacement finds the exact optimum 20. These examples establish behavior and show the value/runtime tradeoff, not a general quality guarantee or large-scale budget compliance.

A seed-808 generated integration smoke run used 16 planets, 64 routes, eight missions, six ships, twelve events and 32 facility candidates. With a 180-minute simulation, 120-minute planning window, default infrastructure limits, and scheduling limits of 24 missions/eight units/300 expanded/900 generated states/two local trials, it completed 25 facilities, retained four construction credits, handled all twelve events and generated five transport requests. Simulation time was 12.438 seconds, with exact conservation, valid JSON round-trip output and zero rejected plans. The initial interacting portfolio used 96 local trials without improvement; later calls had no affordable eligible projects. These are the historical Phase 8 measurements.

## Phase 9: dynamic replanning

Source: [reverse dependency indexes](chronos_nexus/dependencies.py), [repair manager](chronos_nexus/replanning.py), [retained-plan replay](chronos_nexus/retained_validation.py), [optional shortest-path bound reuse](chronos_nexus/path_reuse.py), and [event/sequence tests](tests/test_replanning.py).

```sh
python -m chronos_nexus simulate examples/minimal.json incremental.json --horizon 60 --replanning incremental --path-reuse off
python -m chronos_nexus simulate examples/minimal.json full.json --horizon 60 --replanning full --path-reuse off
python -m chronos_nexus simulate examples/minimal.json reused-bounds.json --horizon 60 --replanning incremental --path-reuse bounds
python -m chronos_nexus validate incremental.json --kind result
python -m unittest tests.test_replanning -v
```

`--replanning incremental` is the default. Python exposes `GreedyScheduler(replanning="incremental", opportunity_limit=12, reuse_bounds=False, risk_weight=1)`. `Simulator(..., replanning_mode="incremental")` also applies selective invalidation to custom/legacy planners; only the greedy scheduler performs bounded reconsideration of unstarted timed jobs. `full` validates every pending decision after an observed change and reconstructs all replaceable pending scheduling work at each planning call. It still protects active work, validates atomically and keeps a feasible incumbent on ties. Both modes use identical observations, forecasting, infrastructure policy, scheduling limits and scoring. Full replanning is a comparison heuristic, not an exact oracle.

### All twelve event examples

| Event | Physical update and planning consequence |
|---|---|
| Wormhole collapse | Prevent subsequent entries; revalidate dependent unstarted routes. A spacecraft already on the arc finishes its traversal. |
| Major route unavailable | Apply an independent block; affected work can use alternatives or wait for an observed recovery. |
| Pirate fleet blockade | Apply another route block with the same operational rules; no invented combat mechanic. Overlapping blocks must all clear. |
| Spacecraft destroyed | Lose that member's cargo/tank contents and fail its active mission; release unused material promises and obsolete route volume. Cancel dependent unstarted jobs. A mission whose ship never started can seek another ship. |
| Emergency medical supplies | Reveal the medicine mission at its release time; consider higher-priority replacement of unstarted work. |
| Production decreases by 60% | Multiply the current resource production rate by 0.4; refresh shortages and check affected promises. Feasible stock-funded work can remain unchanged. |
| New colony discovered | Introduce the declared site, population, inventory and connecting routes; include its needs and startup supplies in allocation and scheduling. |
| Significant population increase | Add population once and update consumption using the existing per-person basis; recheck affected stock buffers and forecasts. |
| Resource temporarily unavailable | Prevent consumption/loading/refueling from that inventory until recovery; stored quantities remain conserved and arrivals may still enter storage. |
| New high-priority mission | Reveal the mission and reconsider eligible unstarted work without interrupting active missions. |
| Route becomes more dangerous | Update risk for subsequent entries; consider a safer feasible unstarted route. Already-entered travel retains its sampled outcome and entry-time risk. |
| Mechanical failure | Disable new operations and pause an active operation with occupancy retained. Original surviving fleet members stay together; no substitution or en-route preemption. |

Recovery timestamps stay inside the simulator. No recovery is assumed for an event without one, and even a scheduled recovery is not visible before it happens. An observed recovery, a newly released mission, discovery, inventory growth/delivery, population loss reducing demand, or construction completion can create an opportunity; repair therefore considers beneficial changes as well as broken constraints.

### Dependencies, validation and repair

Each live decision has a typed owner `(job, id)`, `(legacy, mission_id)` or `(build, facility_id)`. Hash-set reverse buckets connect owners to routes, ships, fleets, locations, `(location,resource)` inventories, delivery-promise mission IDs, occupancy edges and concrete reservation records. Forward sets support removal/replacement without scanning every bucket. Separate parent/child sets connect job dependencies. Completed predecessor anchors remain only while live children refer to them. Started construction and active operations remain indexed for consequence detection; indexing them does not make them cancellable.

Indexes are updated when commitments are installed, replaced, invalidated, advance to another step, finish or lose members. A fleet loss releases only the lost member's future loads/refuels and nominal capacity contribution; surviving members retain their cargo and commitments. The physical ledger records destruction separately from reservation release. Tests check reverse/forward consistency and agreement between indexed owners and the actual live jobs after interacting event sequences.

```text
integrate physical state and reveal all changes at this timestamp
query reverse buckets for the changed objects; follow downstream links
include observable missed nominal completion times and actual occupied edges
for affected pending jobs in start-time order:
    detach and replay the ancestor prefix against other retained commitments
    if invalid, release this job and all dependent unstarted work
for affected legacy assignments:
    detach their own promises and independently preflight again
identify bounded opportunity candidates, including newly useful routes/resources
run the existing greedy scheduler against retained commitments
keep unchanged dependency components with their original IDs and reservations
validate the entire replacement; commit only feasible improving changes
record invalidated, retained and newly scheduled/repaired mission IDs
```

Retained-job validation uses the operational replay validator independently of the scheduler's path search. Pending predecessors are replayed as a prefix. An active predecessor supplies a nominal terminal location, fuel and cargo state only while its public progress and remaining constraints still support that schedule. Missed nominal times, disabled members, blocked future legs or unavailable preparation resources invalidate that assumption and propagate to descendants. Current physical inventory and the consumption buffer through retained withdrawals remain shared; future production and arrivals do not finance new loads. Invalidating an unstarted prefix releases its whole indexed descendant closure, filters obsolete route reservations in one pass, removes inventory holds, and returns still-live missions to pending status. Deadlines and cancellations retain their recorded failure/cancellation status.

Feasible unrelated work remains fixed. Opportunity searches consider at most twelve pending jobs, ordered by increasing total mission priority/importance, then start time and ID. Weak graph components exclude disconnected work from global opportunities such as a reopened route; this is a coarse scope reduction, not a route-feasibility proof. Existing candidate/path/order limits still apply. Reconstructed components with identical ships, cargo, steps, fleet and dependencies retain their original IDs and reservations, even when another component improves. New descendants requiring a changed chain prevent that preservation. On a non-improving replacement, the old feasible work stays and compatible new jobs from that trial are independently replayed against it, without another routing search. `scheduling_statistics.retention_checks` counts these additional checks, bounded by the mission-candidate limit. On a validation error, the transaction leaves stock, statuses, holds, indexes and jobs unchanged.

The Phase 9 greedy path queue orders nominal arrival plus `risk_weight * sum(route risk * nominal occupied minutes * member count)`, then operating/fuel cost and fuel remaining. Replacement quality still first maximizes whole-mission priority/importance and mission count, then minimizes operating/fuel cost plus this weighted exposure, then completion times. The default risk weight is one; `risk_weight=0` restores the earlier Phase 7 preference. The standalone `schedule_quality` and tiny Phase 7 exact reference retain their historical zero-risk objective, so use zero weight for comparisons with that reference. This known-risk preference enables a response to a newly dangerous route; it does not introduce a new uncertainty model or Phase 10 optimization.

### In-transit safety and information boundary

No active operation is split, reassigned or preempted. A blocked future leg waits at a node while its cargo stays aboard; a block on the current leg does not stop or teleport traversal. A mechanical pause freezes progress and retains actual occupancy. Once a nominal completion time is missed, a public nominal-time wake-up exposes the delay without revealing the sampled duration. A paused/overdue occupied arc gets a conservative observation-only exclusion interval through the simulation horizon. This interval means its release time is unknown, not that recovery is predicted at the horizon; it disappears when release is actually observed. Conflicting unstarted route promises are then revalidated/released. Start-time occupancy checks remain authoritative.

A confirmed delivery's ETA becomes unknown when the active operation is observably late, disabled or blocked on a future leg, even when its old final ETA has not passed. Incoming cargo is never invented from an unknown ETA. Live promises still suppress duplicate proactive requests under the existing conservative allocation policy. Neither the dependency index, public change journal, active-step observations nor reused path tables contain private event streams, recovery times, RNG state, sampled remaining durations or actual future arrivals. Identical revealed histories with different future recoveries produce identical prior observations.

`plan.replanning` reports batch consequences. `invalidated` identifies removed promises, `retained` identifies surviving original work, and `repaired` identifies missions newly committed in that planning batch; it does not claim they have already arrived. Repairs deferred to a later recovery appear in that later batch, and final mission statuses remain authoritative. Rows for the same timestamp can describe overlapping consequences and must not be added as disjoint totals. `replanning_statistics` counts change batches, affected decisions, replay validations, removed jobs/legacy assignments, retained-job snapshots, bounded opportunity candidates/omissions, dependency links visited and index updates. Changes include internal observed deliveries, production and completion notifications as well as the twelve exogenous event types.

### Correctness, update complexity and limits

Assume the prior committed plan is nominally feasible. Every indexed constraint-changing event identifies all decisions referencing its objects; inventory keys cover both withdrawals and receiving storage. Reverse closure includes downstream dependencies. The replay check restores the candidate's own promises only in detached state and checks them against retained work; affected ancestor prefixes are validated before their descendants. Surviving commitments therefore retain nominal feasibility under the current observed state and the declared conservative stock model. If no repair is found, released work remains pending/unmet instead of retaining an invalid promise. Atomic replacement preserves joint stock/capacity constraints; generation tokens make obsolete start/completion events inert. Independent physical checks and exact accounting continue to enforce stock, cargo, fuel and actual occupancy when later disruptions invalidate nominal assumptions. This is a feasibility/rollback argument, not a guarantee of deadline success under future events or globally optimal repair.

Let J be live pending jobs, D predecessor links, A route reservations, L total indexed object references, Q affected decisions, and W the full observation size. Reverse/forward hash operations take expected O(k) work to install/remove k references; a changed-key query visits its incident bucket entries, and downstream traversal costs O(reached owners + reached dependency links). Index space is O(L+D). Building a job's keys currently scans its steps and reservation list, O(P+A); refreshing many jobs can therefore still cost O(JA + total steps). Indexing does not make every lifecycle operation constant time.

A repair batch scans pending metadata and sorts affected jobs, O(J+Q log(Q+1)). Each affected replay still builds a detached observation and ancestor/closure structures: conservatively O(W+J+D+Validate(Pq,A)), where `Validate` is the Phase 7 replay bound for that prefix. Thus selective validation reduces the number of replays from J to Q, while each replay still has input-wide costs. Bulk invalidation costs O(A + removed references/steps + reached dependency links), plus O(J) retained-status reporting. Opportunity component discovery costs O(V+E), and candidate sorting costs O(J log(J+1)) before the twelve-job cap. Change-journal snapshots can cost O(CJ) time/retained report space for C notifications in a batch. Forecasting, infrastructure evaluation and snapshot creation still scan their inputs each call; this is incremental decision repair, not a fully incremental simulator or allocation solver.

Repair remains heuristic. A shared shortage can cause a conservative subset of commitments to be released; the retained subset is not an optimal priority allocation. The opportunity cap and coarse component scope can miss improvements. Fixed pending chains are not extended with new jobs until their ships become available or the whole chain is reconsidered. New work dependent on a rejected replacement may wait for another observation. Active operations can wait indefinitely for an unknown recovery. Dense dependency overlap can make Q approach J, eliminating most savings, and reporting/index maintenance can dominate small instances. No distribution-free average-case speedup or repair-quality ratio is claimed. These archived Phase 9 comparisons use equal declared search-work limits and predate Phase 11 process containment; they make no hard runtime-compliance claim.

### Shortest-path state reuse is a separate experiment

The default discards reverse travel-bound tables between calls. `--path-reuse bounds` optionally retains at most `SchedulingLimits.bound_caches` tables (default sixteen), keyed by destination, common speed, cargo occupancy and minimum member tank capacity. An O(E) signature covers route IDs/order, endpoints, availability, positive reliability, reference duration, fuel and capacity. Any signature change clears all tables, even if a finer dependency analysis could retain some. Risk-only changes do not alter travel lower bounds, but graph edge objects are refreshed so path pricing uses current risk. No route labels, stock ledgers, time windows, occupancy decisions or complete paths are reused.

For an unchanged signature and matching query key, the previous reverse Dijkstra distances remain exact lower bounds for the same relaxed graph. A changed signature forces fresh computation; the cache never claims to repair shortest-path trees after deletions or additions. Signatures and adjacency consume O(E) work/space, retained tables O(CV) for C cached queries, and each fresh table O((V+E) log(V+E)) work. `reused_bounds`, `bound_signature_edges` and `bound_invalidations` separate these costs from forward labels and validation. Reduced node counts alone do not establish a runtime benefit.

### Tests and measured comparisons

The full suite passes 221 tests, including 35 new Phase 9 tests. Dedicated tests cover each of the twelve events, exact 60% production reduction, unstarted replacement, unknown/overlapping recoveries, reopened-route and restored-inventory opportunities, atomic rollback, salvaging compatible new work after incomplete reconstruction, stable same-time ordering, downstream release, original-ID retention, legacy assignments, live index consistency, fleet loss before loading, destruction after loading, public nominal-delay detection, actual route capacity, active future-leg ETAs, no en-route preemption, conservation and JSON round trips. Six seeded interacting event sequences run under both repair modes. Reused and fresh bound searches are compared after risk, availability, duration, fuel and capacity changes.

Local Python 3.14.3 repair measurements use `tests.test_replanning.repair_fixture(n)`: n independent two-node corridors, n ships available at minute twenty, n missions, a forty-minute horizon and four 60% production reductions at one source. There are no hidden stochastic route outcomes. Each mode receives the same deterministic events, information boundary and `SchedulingLimits(missions=32, units=32, path_states=200, path_generated=600, local_trials=0)`; allocation, construction and cross-call bound reuse are off. Both complete every mission with identical scores and zero rejected plans. Times are medians of three simulator runs, excluding input construction/loading/serialization; initial scheduling is included.

| Corridors | Mode | Median ms | Replay validations | Scheduling candidates | Forward labels expanded | Score |
|---|---|---:|---:|---:|---:|---:|
| 4 | Incremental | 160.748 | 4 | 16 | 12 | 74.960 |
| 4 | Full | 358.356 | 16 | 96 | 72 | 74.960 |
| 8 | Incremental | 344.566 | 4 | 64 | 24 | 74.920 |
| 8 | Full | 832.678 | 32 | 384 | 144 | 74.920 |
| 16 | Incremental | 705.972 | 4 | 256 | 48 | 74.840 |
| 16 | Full | 2466.762 | 64 | 1536 | 288 | 74.840 |

This fixture isolates sparse dependencies and repeated feasible work, where selective repair should save effort. It does not establish superiority on dense contention or globally coupled scheduling. Equal seeds alone would not pair stochastic outcomes when policies traverse different routes; the deterministic comparison avoids that confound.

The separate bound-reuse measurement uses `reuse_fixture(80)` (83 locations, 84 routes), nine planner calls per mode, and the same bounded scheduler settings exposed by the test helper. Each cached/fresh pair produces identical proposals. A changing-graph case toggles one unused arc's availability every call. Times are median planning milliseconds; bound-node and signature counts total all nine calls.

| Graph | Reuse | Median ms | Bound nodes | Cross-call table hits | Signature edges scanned | Invalidations |
|---|---|---:|---:|---:|---:|---:|
| Unchanged | Off | 79.386 | 1494 | 0 | 0 | 0 |
| Unchanged | Bounds | 79.045 | 166 | 16 | 756 | 0 |
| One arc toggles | Off | 85.557 | 1486 | 0 | 0 | 0 |
| One arc toggles | Bounds | 85.494 | 1486 | 0 | 756 | 8 |

Reuse removes most bound preprocessing on the unchanged graph, but total measured time is essentially unchanged at this scale; the small differences are within ordinary local timing noise. Graph changes eliminate reuse and add signature checking. The feature therefore stays opt-in, and no general speedup is claimed.

A seed-909 generated integration smoke run used eight planets, 24 routes, four missions, four ships, all twelve event types and eight infrastructure candidates, with a 180-minute run and 120-minute planning window. Scheduling limits were 24 missions/eight units/300 expanded/900 generated states/two local trials. It completed five missions (including proactive requests), generated four transport requests, completed eight facilities and handled all twelve events in 5.080 simulation seconds, with exact conservation, a consistent live index, valid JSON round-trip output and zero rejected plans. Its affected decisions were already active rather than pending, so it exercised integration and in-transit handling rather than selective replay speedup. The targeted corridor and sequence tests cover that separate case. These are Phase 9 reference measurements.

## Phase 10: Predictive Budgeted Repair

Implementation: [hybrid.py](chronos_nexus/hybrid.py), [nominal horizon evaluation](chronos_nexus/horizon.py), [shared search allowance](chronos_nexus/search_budget.py), [tests](tests/test_hybrid.py), and [reproducible comparisons](benchmarks/phase10.py). The design and its clarification of analysis, correctness, parameter sensitivity, and pruning measurement were reviewed and approved before implementation.

### Contribution and objective

PBR addresses a specific limitation of the existing pipeline: construction fixes spending before flow allocation and executable scheduling. A failed delivery cannot previously cause the planner to reconsider that construction or retry a different donor systematically. PBR adds feedback between these decisions. For example, an attractive research project can consume the cargo needed for an urgent mission; a joint trial can defer the project, restore its material budget, and execute the mission instead. A flow-selected source that no spacecraft can reach can be excluded in a later allocation trial.

Established techniques are Dijkstra lower bounds, successive shortest augmenting path minimum-cost flow, restricted integer-budget knapsack DP, greedy construction, dependency repair, and local search. The project contribution is the specific combination of shortage/deadline urgency, scarcity screening, cross-component repair neighborhoods, and urgency-weighted allocation of measured improvement effort. Simply combining algorithm names is not the contribution. No claim of research-wide novelty, integrated optimality, or universal speed/quality improvement is made. No external optimizer is used.

The planning objective is a **nominal estimate of the existing A9 CivilizationScore**, through `min(now + planning_horizon, simulation_horizon)`. A detached rollout reuses the resource/mortality integrator, simultaneous construction effects, and the same score formula and normalization scales as final evaluation. It includes revealed historical score contributions, known transfers, loading/refueling withdrawals, construction materials, completion times, and nominal future transport cost/risk. Generated requests never increase the external-mission success denominator. Construction reports identify the final choice as `hybrid`, `exact=false`, and label their value as the whole-plan nominal score.

The rollout assumes successful nominal travel, ignores unrevealed events, and gives no arrival or mission-success credit to unknown-ETA promises. Their public reservations remain represented. It does not infer a recovery time. A positive risk-exposure penalty is not a model of stochastic success. Phase 11 adds optional public probability analysis; the Phase 10 comparisons below retain the nominal policy. Nominal resource/mortality replay is exact for its supplied deterministic timeline; that timeline is only a forecast. Actual outcomes are measured by the unchanged simulator score. The forecast horizon can undervalue missions whose deadlines lie beyond the window, and there is no terminal value approximating all subsequent decisions.

### Explicit rules and search bounds

For target `i`, use

```text
slack_i = shortage_onset_or_deadline_i - now - optimistic_response_minutes_i
urgency_i = loss_i * (1 + 1 / max(1, screened_alternatives_i))
            / (1 + max(0, slack_i) / 60)
```

External-mission loss is `priority * importance`. A proactive cargo target uses `min(cargo_amount, forecast_unmet) * resource_importance / resource_unit_scale`, multiplied by two for essential resources. Existing unassigned generated requests still receive urgency from physical unmet demand; promise suppression separately prevents new duplicate requests. This distinction matters when a live promise has no known arrival. Overdue shortage targets keep their urgency; new proactive deliveries can provide useful late relief up to the bounded horizon. Existing missions retain their deadlines and remain indivisible. Partitioning a new aggregate shortage into whole requests is the existing Phase 6 behavior.

Screened alternatives count individually compatible available ships; coordinated fleet feasibility is checked later. Reverse shortest-time tables use the fastest ship, relax fuel/refueling and congestion, and include repositioning before loading. Waiting for a future mission release overlaps permissible repositioning. These are optimistic lower bounds, not feasible ETAs. At most sixteen screening tables are cached in one trial. Passing the screen never authorizes an assignment.

Targets are ranked by decreasing urgency, deadline, then ID; at most 64 are admitted, additionally limited by the configured scheduling mission cap. Up to sixteen eligible construction candidates are ranked by the existing horizon portfolio proxy per integer credit. A completion at the horizon remains eligible for final asset benefits; later completion is excluded. The existing portfolio selector seeds construction using certified DP or its interacting heuristic. Its proxy differs from the final joint score, so the seed is always re-evaluated. Individual ranking can miss complementary construction projects.

Safety repair precedes improvement: Phase 9 invalidates affected work and releases dependent reservations. Direct callers' flagged pending jobs are also replayed when preparing the fallback. PBR reconstructs only the selected reconsideration scope, including full descendant closures; unrelated feasible commitments stay fixed. Repair candidates use urgency ordering; physical predecessor order is enforced by replay and newly constructed job chains. Equivalent unchanged components retain their original IDs. Active operations and started construction are fixed.

Three neighborhoods operate on detached proposals:

- **Transport:** promote up to two mission seeds in the ordering, exclude one current mission/ship pairing, or try route-search risk weights zero and three. At most eight alternative ordering seeds are enumerated per neighborhood; dependent assignments are rebuilt together.
- **Allocation:** exclude one failed donor/resource pair (or a current donor when all succeeded), or prioritize a different demanded resource in the shared residual-capacity flow ledger. Reconcile every resulting request with actual spacecraft.
- **Construction:** remove, add, or swap one unstarted proposed facility and rebuild the resulting allocation and transport. Started projects are never canceled.

Each operator is tried once when applicable and affordable. For subsequent trials, four out of five select the largest `pressure * sum(positive_score_gain) / sum(measured_seconds)` over that operator's last four trials. Transport and allocation pressure equal the summed urgency of unscheduled admitted targets. Construction adds `sum(max(0, 1 - (now + construction_time) / simulation_horizon))` over unstarted public facilities, so development still receives effort when transport demand is met. Failed and non-improving trials have zero gain. Every fifth trial explores the least-attempted available operator, with stable ties; the fixed-effort ablation always uses this rotation. Work types are counted separately rather than treating a DP cell as equivalent to a route label.

Default search limits per invocation are 24 joint trials, 20,000 expanded/60,000 generated route labels, 50,000 route-bound nodes, 50,000 flow nodes/2,000 flow searches, 200,000 DP cells, 4,000 portfolio evaluations, 200,000 forecast segments, 100,000 rollout segments, 200,000 screening operations, 10,000 scheduling candidates, and 50,000 allocation exploration nodes. These allowances are shared across the seed and every trial. The existing per-leg, unit, flow-network, and cache limits also apply. Choice signatures suppress repeated configurations, and a fully explored bounded neighborhood stops early. Trace retention is capped at 2,048 rows; omitted rows are counted.

The search uses 90% of the configured per-planning-call time; the remainder is reserved for validation/fallback. Cooperative checks occur inside routing, flow, DP, portfolio evaluation, forecasting, and rollout integration. OS process peak memory is sampled conservatively during checks. Allocation, validation, snapshot creation, and individual Python operations are not preemptible. These cooperative limits do **not** prove hard time or resident-memory compliance. The separate Phase 11 supervisor is described below; archived Phase 10 measurements predate it. A budget stop returns the last validated incumbent; if no trial completes, it returns the validated fallback with no new action. Shortages can remain.

```text
fallback = retain feasible work; cancel flagged invalid unstarted closures
best = fallback
start shared work/deadline/memory allowance
evaluate best using public history and the common nominal horizon
scope = detach selected reconsideration closures, keeping other commitments
seed = select construction; forecast; allocate; screen; schedule; validate; score
if seed improves best: retain seed
repeat at most 24 times while allowance remains:
    select an available neighborhood using measured effort rules
    construct a previously untried joint proposal in detached state
    independently replay all proposed actions against retained commitments
    evaluate the same nominal horizon
    replace best only on score improvement greater than 1e-10
    record accepted quality, elapsed time, and separate work counters
validate and return best; simulator commits cancellations/new holds atomically
```

### Correctness and limitations

Inductively, the fallback is validated before search and only independently validated proposals become incumbents. Search exceptions and rejected candidates cannot change the physical world or its reservations. Trial-specific risk and ship restrictions are restored even when search stops. Final submission uses the existing atomic release/install transaction. Shared stock validation includes construction, fuel, cargo, retained withdrawals, and consumption buffers. Flow uses one residual volume ledger for all resources; operational replay independently checks timed shared route occupancy and each fleet member's capacity/fuel. Resource exports retain the Phase 6 reserve policy. Proactive requests enter the world only when an executable job was accepted.

This establishes operational feasibility under observed/nominal assumptions and atomic rollback, not immunity to future failures or globally optimal resource allocation. The evaluator and validator have different jobs: a high forecast score never permits an invalid action. Exact flow and integer DP retain their restricted guarantees only when their respective algorithms finish; interruption returns no partial result labeled exact. The integrated construction report is heuristic even if DP supplied its seed.

Safe screening uses compatibility and optimistic travel lower bounds. Candidate caps, single-donor exclusions, and small construction/order neighborhoods are heuristic reductions. They can omit the only useful donor, an important low-ranked mission, or a multi-project improvement requiring several simultaneous removals. A seed worse than the fallback may need multiple intermediate changes that this strict-improvement search cannot reach. The 60-minute smoothing, essential weight two, and effort schedule are exposed defaults, not proved optimal coefficients. Sensitivity and ablation results below do not establish a general approximation ratio.

### Time and space analysis

Let `N = VR + E + S + M + F + A` describe the observed data, where `V/E` are locations/routes, `R` resource types, `S` ships, `M` revealed missions, `F` facilities, and `A` commitments/reservations. Let `q` be admitted targets, `u` eligible scheduling units, `l` job-prefix length, `T <= 24` joint trials, and `K` total stock/death segments in a rollout.

| Part | Time bound, excluding rational bit costs | Extra space |
|---|---|---|
| Urgency screening | Worst `O(M((V+E) log V + SR))`: up to two reverse searches per target after cache eviction, plus ship/cargo checks | `O(V+E+SR)` plus sixteen `O(V)` tables |
| Candidate sorting | `O(M log M + F log F)` after scoring candidates | `O(M+F)` |
| Nominal evaluation | `O(N + X log X + KR + Jl)`, for `X` known transfer/completion records and `J` timed jobs | `O(N+X)` |
| Transport construction | Up to `O(qu)` candidate operations (including bounded fleet variants), each with the Phase 7 route search and independent replay; grouping/partition scans also depend on `q` and fleet size | Bounded labels with path/stock state, retained job chains and reservations |
| Whole hybrid | `O(C_repair + C_facilities + (T+1)(C_forecast + C_flow + C_screen + C_schedule + C_validate + C_rollout))`, plus fallback replay and bounded neighborhood enumeration | Input/snapshots, a constant number of complete trial plans, component workspace, and bounded trace/configuration history |

Component bounds from Phases 5–9 remain applicable: flow has an augmenting-search factor; knapsack DP is pseudo-polynomial in the integer credit budget; unrestricted constrained scheduling can have exponential state growth. Resource/rational magnitudes and mortality boundary counts affect actual work. The shared caps stop exploration rather than proving a smaller unrestricted search space. DP allocation is charged by reserved table cells; a deadline within a row can stop before all those cells are evaluated, so that counter is a conservative work reservation, not a count of completed transitions.

Even the best completed no-action case scans public state and performs validation/evaluation, so the hybrid has nonzero `Omega(N)` overhead. Cache hits and early pruning reduce actual work but do not remove snapshot/validation costs. No distribution-free average-case complexity is claimed; measured medians are observations, not theoretical expectations. Peak space includes `O(N)`, up to sixteen tables in each bound cache, bounded route labels carrying step/stock prefixes, the capped flow graph, the DP table, and a constant number of full proposals. Output/simulator histories and the public historical score snapshot also grow with revealed work. These costs preclude inferring extreme-scale performance from small experiments.

### Usage and reproducibility

The existing default remains `greedy`. Select the original contribution explicitly:

```sh
python -m chronos_nexus simulate examples/minimal.json hybrid-result.json --scheduler hybrid --planning-horizon 60
python -m chronos_nexus validate hybrid-result.json --kind result
python -m chronos_nexus simulate examples/minimal.json hybrid-fixed.json --scheduler hybrid --hybrid-ablation adaptive
python -m unittest tests.test_hybrid -v
python -m benchmarks.phase10 --repeats 3 --output benchmarks/phase10-results.json
```

`--hybrid-trials` sets the joint trial cap. `--hybrid-ablation` accepts `prediction`, `reduction`, `joint`, `repair_order`, or `adaptive` (default `none`). Python callers can change `HybridPolicy`, including urgency constants, candidate limits and shared work caps. The prediction ablation removes predictive urgency while retaining physical forecasts needed for allocation and safety; it is not a claim that all prediction was disabled. The reduction ablation removes hybrid target/facility caps, while preserving the same safety checks, component bounds and time/work budgets. The repair-order ablation uses historical priority ordering only for reconsidered missions. The joint ablation permits transport search but freezes the initial construction/allocation choices. No ablation bypasses feasibility validation.

Results add `hybrid_statistics` and `hybrid_trace`; each trace row identifies the observation/call, operator, elapsed planning seconds, validated incumbent's nominal score, acceptance flag, and separate work counters. Convergence is meaningful **within** an observation; new events and a moving horizon can change its starting score. Search-space reduction in a single simulation remains unavailable without a paired run. The benchmark computes any comparison externally from matching cases and limits.

### Measured comparisons and ablations

[Raw main results](benchmarks/phase10-results.json) contain 231 fresh-process runs: seven cases, eleven policies, three repetitions each, on Windows/Python 3.14.3. Construction and donor cases were development counterexamples. The later mixed event cases use a separate fixed seed, 1010, without retuning the approved defaults after their results. `mixed2/4/8` have 6/12/24 locations, 8/16/32 routes, 6/12/24 initial missions, and 2/4/8 ships; additional missions and route interruptions are revealed during execution. The pruning case has 72 simultaneous missions. These are local algorithm experiments, not the professor's four-scale scalability evaluation.

All policies receive the same public information, two seconds per planning call, a 10% reserve, 512 MiB memory threshold, and the same shared work allowances. Route-search caps are 300 expanded/900 generated labels per leg; the pipeline has twelve order trials and the hybrid has up to 24 joint trials. Different trial types have different costs; their shared allowances and elapsed budgets are comparable, not their raw trial counts. Non-anytime controls return a safe empty proposal if interrupted. No control was interrupted in the main matrix; each full-search hybrid variant hit one time cutoff in each `mixed8` run. Budget stops preserve validated plans.

Times below are medians of setup, simulation, result serialization and round-trip validation. Raw records additionally contain simulation-only time and parent-measured full subprocess wall time, including interpreter/import overhead. Peak resident memory is measured after serialization in a fresh process per run, including the common benchmark/test-fixture imports. No Python allocator-only memory estimate is substituted for RSS. All 231 runs passed conservation and index checks with zero rejected plans. Repetitions share a dataset and measure execution variation; they are not independent random galaxies or confidence intervals for general performance.

| Case | Baseline score / ms | Pipeline score / ms | PBR score / ms |
|---|---:|---:|---:|
| Construction conflict | 74.995 / 94.1 | 55.100 / 135.1 | 74.995 / 205.4 |
| Unreachable preferred donor | 52.083 / 61.0 | 52.083 / 97.5 | 70.823 / 217.8 |
| Dynamic repair | 74.972 / 164.0 | 74.972 / 249.9 | 74.972 / 525.2 |
| Mixed 2 | 63.521 / 146.8 | 67.078 / 570.3 | 67.078 / 1,046.2 |
| Mixed 4 | 62.678 / 245.3 | 66.336 / 1,449.5 | 67.488 / 2,425.1 |
| Mixed 8 | 62.368 / 535.3 | 65.866 / 4,062.7 | 65.866 / 4,368.2 |
| Pruning | 55.439 / 152.2 | 56.308 / 777.7 | 56.308 / 1,034.3 |

The baseline is the preserved priority-first, origin-only scheduler with Dijkstra, allocation disabled and ID-order construction. The pipeline is the current greedy scheduler with prediction, flow, infrastructure selection and local search. PBR improves the pipeline on the two conflict fixtures and Mixed 4, but takes longer on every main case. The baseline already solves the construction conflict cheaply because it schedules the mission before construction. PBR is not uniformly better than either reference and remains opt-in.

| Policy / ablation | Construction score | Donor score | Mixed 4 score | Mixed 8 score | Sum of seven median runtimes (s) |
|---|---:|---:|---:|---:|---:|
| Pipeline | 55.100 | 52.083 | 66.336 | 65.866 | 7.343 |
| Pipeline without local search | 55.100 | 52.083 | 66.321 | 65.851 | 2.473 |
| Pipeline without allocation | 55.100 | 52.083 | 66.336 | 65.866 | 6.763 |
| Hybrid seed only | 55.100 | 52.083 | 66.321 | 65.851 | 3.080 |
| PBR | 74.995 | 70.823 | 67.488 | 65.866 | 9.822 |
| Without predictive urgency | 74.995 | 70.823 | 67.488 | 66.267 | 10.778 |
| Without candidate reduction | 74.995 | 70.823 | 67.488 | 65.866 | 10.175 |
| Without joint repair | 55.100 | 52.083 | 67.488 | 65.866 | 10.076 |
| Without urgency repair ordering | 74.995 | 70.823 | 67.488 | 65.866 | 10.306 |
| Fixed improvement effort | 74.995 | 70.823 | 67.488 | 65.866 | 10.399 |

Joint repair is necessary for the two demonstrated cross-component gains. Predictive urgency does not improve these main outcomes: its ablation reaches 66.267 twice and 65.866 once on Mixed 8, compared with 65.866 in all three PBR runs. Both variants hit the time cutoff, so the available search prefix and timing variation contribute to the comparison. The experiment provides no general evidence that adaptive effort or urgency repair ordering improves final score. A separate targeted test demonstrates that urgency repair ordering can reduce shortages while preserving mission completion, but that is not a broad empirical guarantee.

| Case | Pipeline / PBR route expansions | Pipeline / PBR schedule candidates | PBR screening operations | PBR rollout segments | Pipeline / PBR peak MiB |
|---|---:|---:|---:|---:|---:|
| Mixed 2 | 199 / 191 | 271 / 163 | 1,251 | 492 | 32.34 / 33.53 |
| Mixed 4 | 517 / 672 | 1,344 / 1,240 | 4,549 | 1,230 | 35.95 / 36.88 |
| Mixed 8 | 1,048 / 905 | 5,798 / 3,262 | 11,352 | 2,189 | 38.72 / 37.43 |

These are medians of separate counters. The additional screening and nominal evaluation work explains why fewer scheduling candidates can still take longer. Mixed 8's reduced exploration also reflects its time cutoff. The largest process peak in the main matrix was 38.92 MiB; this is evidence for these inputs only. The donor case used 224 PBR flow-node expansions versus 40 in the pipeline, illustrating the cost of retrying allocation. DP seeded the construction case with four reserved cells; no integrated exactness follows.

In the complete paired pruning runs, target reduction lowered scheduling-candidate evaluations from 2,765 to 2,490, a **9.95% reduction**, with the same final score. Route expansions remained 306 in both variants, so their reduction was **0%**. The corresponding median inclusive times were 1,079.9 and 1,034.3 ms. This percentage describes measured candidate evaluations, not the size of the unrestricted feasible state space. Budget-truncated Mixed 8 pairs have unavailable reduction percentages in the benchmark report.

For convergence, the construction fixture's first planning call improved the nominal incumbent from 55.000 to 74.995 at a median 52.52 ms; the donor fixture improved 52.083 to 70.823 at 48.36 ms. Mixed 4 reached its first-call best nominal score of 65.839 at 1,023.14 ms; the later realized score was 67.488 after newly observed events and further planning. Raw traces preserve the full progression against elapsed time and work. Strict acceptance makes each call's recorded incumbent score nondecreasing, without implying monotonic realized performance across events.

![Phase 10 measured quality, runtime, memory and nominal convergence](benchmarks/phase10-comparison.svg)

The figure is generated with optional matplotlib using `python -m benchmarks.plot_phase10`; the optimizer and tests retain standard-library-only dependencies.

### Sensitivity, exact reference and verification

[Sensitivity records](benchmarks/phase10-sensitivity.json) contain 63 further fresh-process simulations: seven configurations, three repetitions, on a competing urgency case, Mixed 8 and the pruning case. All passed conservation/index checks with no rejected plans. These experiments change one setting at a time; they do not fit new defaults to the measured outcomes.

| Setting | Mixed 8 median score | Median inclusive ms | Time cutoffs across three runs |
|---|---:|---:|---:|
| Approved defaults | 65.866 | 4,294.9 | 3 |
| Essential multiplier 1 | 65.866 | 4,477.9 | 3 |
| Essential multiplier 4 | 65.866 | 4,772.0 | 3 |
| Urgency smoothing 15 minutes | 65.851 | 6,612.5 | 4 |
| Urgency smoothing 240 minutes | 65.866 | 4,678.9 | 3 |
| Eight target/facility candidates | 65.851 | 3,893.6 | 1 |
| Six joint trials | 65.851 | 3,128.4 | 0 |

The essential multiplier variants had equal final quality on these cases. Fifteen-minute smoothing produced scores from 65.851 to 65.866 on Mixed 8, with a median regression. Reducing the candidate/trial limits saved time at a small quality cost there. All settings tied at 56.225 on the competing urgency fixture and 56.308 on pruning; six trials reduced pruning's median runtime from 1,037.5 to 827.3 ms. These limited observations do not establish optimal weights or robustness across unknown galaxies. The approved defaults remain configurable, and no broad performance benefit is asserted for them.

Reproduce sensitivity and the separate exact reference with:

```sh
python -m benchmarks.phase10 --cases urgency mixed8 pruning --policies hybrid essential1 essential4 smooth15 smooth240 targets8 trials6 --repeats 3 --output benchmarks/phase10-sensitivity.json
python -m benchmarks.phase10 --reference --output benchmarks/phase10-reference.json
```

The [tiny reference](benchmarks/phase10-reference.json) has three static missions, three sites, one ship, eight minutes, no construction and no events. The independent exhaustive scheduler completed 2,674 states and proved weighted mission value **6**. The baseline and greedy seed achieved **5**; the pipeline with local search and PBR both achieved **6**. This is the Phase 7 reference's restricted mission-value objective, not a proof of integrated CivilizationScore optimality. A separate hybrid test exhausts the feasible subsets of two competing facilities and checks the joint swap against their optimum. Existing independent flow/DP exhaustive tests remain in the complete suite.

All **253 tests** passed in the Phase 10 suite, including 32 Phase 10 tests. New coverage includes urgency/scarcity, safe release-time bounds, material-versus-mission conflicts, alternate donors, late relief, shared capacity under changed resource order, reserves, duplicate promises, completion exactly at the horizon, unknown ETAs, changed pending dependency closures, urgency repair ordering, fleet constraints, mechanical pauses, detached rollback, time/memory/work interruption, monotonic per-call convergence, ablations, and result round trips. Deterministic nominal rollouts are checked against simulator execution, including mortality and completion effects. The full suite also preserves all Phase 9 event/sequence coverage.

Compilation and the hybrid CLI/result-validator smoke checks passed. A separate seed-1019 integration run used eight planets, 24 routes, four missions/ships, all twelve events and eight facilities, with a 180-minute simulation, 120-minute planning window, three joint trials, and one second per planning call. It handled all twelve events, completed one mission and eight facilities, and reported three budget stops with zero rejected plans, exact conservation and a consistent dependency index. Its score was 51.770. It is an integration/fallback check, not an improvement or runtime benchmark.

The measured contribution is joint repair that fixes concrete failures of the one-way pipeline. Its extra forecasting/evaluation work often costs more than the score gain warrants, and several proposed rules show no benefit or a regression in these experiments. The Phase 11 implementation and measurements follow. The professor's four-scale evaluation and final report audit appear in Phases 12–13 below.

## Phase 11: uncertainty and adaptive control

Implementation: [uncertainty](chronos_nexus/uncertainty.py), [algorithm controller](chronos_nexus/control.py), [cooperative run accounting](chronos_nexus/runtime.py), [bounded fixed planners](chronos_nexus/bounded.py), [streamed checkpoints](chronos_nexus/runner.py), [process supervisor](chronos_nexus/supervisor.py), and [OS containment](chronos_nexus/process_limits.py). This phase implements specification A7/A10 without changing the A9 civilization score or introducing mission splitting, replacement fleet members, or en-route preemption.

### Probability model and information boundary

At each actual edge entry, sample the declared rational travel multiplier, then round `max(1, ceil(reference_minutes * multiplier / speed))`. The supplied multiplier mean is exactly one; rounding can increase the actual expected integer duration. Independently sample route survival and spacecraft survival. A failed traversal destroys that member, including its remaining tank/cargo; both independent trials are recorded even if the route trial fails. Route risk remains an exposure preference, not a second failure probability. Explicit mechanical-failure events still pause ships until recovery is actually observed. Unknown recovery times are not guessed.

Coordinated fleets use the original group's minimum speed. Members receive independent duration and survival trials and synchronize at the maximum duration of surviving members. A member loss releases only its own cargo/material obligations; surviving original members continue. Runtime occupancy, downstream cancellation and accounting checks remain independent of forecasts. A sampled delay can invalidate later nominal reservations; the simulator repairs these before another assignment can overbook the physical route.

Random streams are separate: world generation, exogenous-event generation, duration, route failure, spacecraft failure, and planner neighborhood ordering. `--event-seed` overrides only the generator's private event stream; without it, the historical world seed derives that separate stream. Changing event seeds leaves initial-world bytes unchanged. Outcome stream **version 2** hashes `(outcome_seed, domain, ship_id, route_id, occurrence)` with SHA-256; exact rational `randrange` draws avoid floating-point probability CDFs. Visiting a different ship/route does not advance another pair's stream. The planner seed affects only bounded same-operator neighborhood alternatives. Observations contain none of these seeds, counters, sampled arrivals, unrevealed events or future recovery times.

Matching keyed traversals with unchanged probability parameters receive identical draws across policies. Different routes, visit counts, or model parameters do not imply identical outcomes. Event tapes and initial worlds are frozen and hashed for paired evaluation; private traversal counters are compared only after execution. This is common-random-stream coupling, not advance knowledge or identical policy-dependent futures. Archived Phase 9/10 stochastic measurements used the earlier outcome stream and are not byte-reproducible with version 2; their published records remain historical evidence.

The professor's example (mean ten hours, range eight to fifteen hours, failure probability 4%, risk 0.12) is representable. A test uses a declared two-point law: eight hours with probability 5/7 and fifteen with probability 2/7, giving exactly ten hours before speed rounding, and route survival 0.96. The probabilities within that range are an explicit example assumption, not specified by the professor.

### Reliability-aware decisions and their limits

`UncertaintyPolicy` adds a nonnegative edge preference to the existing nominal arrival/risk ordering:

`20 * [-log(product of route and member survival)] + max(0, rounded_mean - nominal_duration) + rounded_duration_standard_deviation`.

Python callers can change these weights. The scheduler also ranks whole-mission partitions by priority × importance × estimated on-time survival. Defaults reject a proposed job if its prefix survival is below 0.05 or its conditional on-time probability is below 0.5. These are policy thresholds, not optimality rules or a requirement to dispatch every feasible mission. Per-leg survival pruning is safe for that necessary threshold because further independent factors cannot increase survival. The final complete job/prefix is checked again.

Public probability evaluation convolves exact rounded duration distributions through loading, refueling and planned waits, including pending predecessors. For a fleet with identical member duration law and common speed, its all-survive completion CDF is the individual CDF raised to the member count; survival multiplies all edge/member factors. This all-original-members model conservatively understates individual deliveries after another member is destroyed. A linear pending chain is exact **conditional on successful travel, the supplied nominal waits, and no additional disruptions/contention**. Branching prefixes use worst-support parent completion, marked inexact. Unknown active-predecessor timing gets an explicit inexact zero lower bound on on-time success. No private residual duration or recovery time is inferred.

Completion distributions retain at most 256 states. When necessary, consecutive sorted times are merged at the latest time, preserving probability mass and making the timing estimate pessimistic; `ProbabilityReport.exact` becomes false. Coarsening is never described as an exact solution. The pure public edge-distribution cache holds at most 128 entries and its keys contain all model parameters. Route path tables keep their existing bounded eviction. Distribution support and rational bit sizes still depend on input size.

Hybrid/controller acceptance uses the Phase 10 nominal horizon score minus a public reliability proxy: for due external missions, subtract `20 * weighted failure probability / total due mission weight`; for generated relief, subtract `25 * min(1, expected lost weighted cargo / max(1, horizon weighted consumption))`. Twenty reflects the combined A9 success reward and failure penalty. The relief term is a heuristic for resource security. Pending and proposed transports are evaluated; fixed active commitments retain the Phase 10 nominal/unknown-ETA treatment. This is **not the expected nonlinear CivilizationScore**, a calibrated chance guarantee under congestion, or a probability model of unknown events. Nominal inventory forecasts and the allocation relaxation remain nominal. Actual conservation, occupancy and mission results determine the final score.

The path search is bounded and returns a preferred path before the complete-job chance filter; it does not exhaust every alternative if that filter fails. Fleet conservatism, limited horizons, candidate omission and these thresholds can leave beneficial work undone. Rejected candidates are not proofs that the underlying mission is impossible. The fleet experiment below deliberately exposes this limitation.

### Meta-optimization rules

The controller uses only the current public state and measured past effort. Its size signal is `edges + revealed_missions * max(1, ships)`. Urgency counts predicted shortfalls whose exhaustion is within sixty minutes (or unknown) plus unassigned missions due within sixty minutes. Uncertainty is the mean route `(1-reliability + multiplier standard deviation)` plus mean spacecraft failure probability. State also includes pending jobs and unstarted construction candidates. Quality is the validated bounded-horizon proxy above; the configurable target defaults to 75 and is not a proven attainable score.

In adaptive mode, apply these rules in order:

1. Hold the validated fallback if available planning time is below 25 ms or memory headroom below 5%, or there is no public work/opportunity.
2. Choose fast greedy if size exceeds 20,000, unassigned targets exceed 256, or memory headroom is below 20%.
3. Hold if the validated estimate has reached the target.
4. Choose fast greedy below 200 ms remaining or after repeated exhaustion reduces the effort multiplier below 0.5.
5. Choose reliability-aware greedy when uncertainty is at least 0.3 and no construction candidates exist.
6. Choose joint hybrid when size is at most 2,000, target gap is at least three, allowance is at least 300 ms, and urgent, pending, or construction work exists; otherwise choose greedy.

| Profile | Mission candidates | Units | Expanded/generated labels per leg | Order-improvement trials | Path tables | Construction DP cells |
|---|---:|---:|---:|---:|---:|---:|
| Fast | 16 | 8 | 80 / 240 | 0 | 4 | 20,000 |
| Greedy | 32 | 16 | 300 / 900 | 4 | 8 | 200,000 |
| Hybrid | 64 | 32 | 500 / 1,500 | 12 | 16 | 200,000 |

Caller-specified smaller limits always apply. Construction candidates are capped with mission candidates; construction local trials are capped at four times the profile trial count. Hybrid gets twelve joint trials and at most sixteen facility alternatives. Exact restricted DP is selected only when the actual integer table fits its cap; other construction uses the existing heuristic. No rounding creates a false exactness claim.

A fast, independently validated seed precedes greedy/hybrid refinement. One outer search allowance shares the existing Phase 10 work caps plus 100,000 uncertainty transitions across feature extraction, forecasts, the seed, refinement, and evaluation. Nested hybrid budgets charge the parent and cannot reset it. Planning time is the minimum of configured per-call time and whole-run time remaining before the output reserve; 90% goes to speculative search. On exhaustion the effort multiplier halves, bounded below by 0.25; successful adaptive calls recover 0.1 up to one. It scales mission/path/trial limits. New events may change the selected algorithm at the next observation.

Fixed comparison mode always chooses its named profile, including the same fast seed and feasibility checks, and disables adaptive early target stopping/backoff. All modes share the same outer time/memory/work ceilings and probability policy unless explicitly ablated. The selector is a transparent heuristic portfolio, not a learned controller, an optimal metareasoning policy, or a guarantee of reaching target quality.

Before speculative search, validate a fallback that retains feasible promises, cancels flagged invalid unstarted dependency closures, and leaves active physical work represented. A candidate replaces the incumbent only after full schedule validation and a strictly better proxy score. Search exhaustion or invalid refinement returns the incumbent; mutation occurs only on simulator commit. Final safety validation runs outside cooperative interruption, and can overrun a soft deadline. Controller trace retention is bounded to 256 rows; omitted rows are counted. Trace estimates are comparable within one public observation, not monotonically across events and changing horizons.

### Whole-run controls, loading and output

`simulate` now defaults to `--limits process`. On Windows, the supervisor creates a Job Object with worker-tree/process committed-memory caps, a sixteen-process cap, and kill-on-close. It assigns the worker before releasing its stdin gate, so scenario loading occurs inside containment. The worker's committed-memory allowance subtracts the supervisor's measured resident footprint. These are **committed virtual-memory limits, not kernel RSS limits**. See Microsoft's [job memory definition](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information) and [job limits](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information). The Windows implementation is exercised by a child that attempts a 128 MiB allocation inside a 64 MiB job and receives `MemoryError`.

On POSIX, the worker sets `RLIMIT_AS` before input loading and tightens it after reading a smaller scenario budget; this limits each process's virtual address space. A process group supports termination. This branch is implemented but was not exercised on the Windows test host. Linux RSS sampling enumerates at most 64 descendants; other POSIX hosts may expose only the worker. It is not an aggregate kernel address-space limit for arbitrarily many children. This application does not spawn solver subprocesses.

An independent supervisor polls wall time and parent-plus-worker-tree resident memory about every 20 ms and terminates the worker tree when exceeded. Scheduling latency, OS operations, polling gaps and parent publication/cleanup can exceed the nominal deadline; reported compliance flags expose the overrun. Sampled RSS may miss transient peaks; Windows committed bytes and POSIX address space are different memory quantities. If containment cannot be established, execution stops with an explicit resource-limit result rather than claiming protected execution. `--limits cooperative` runs in-process without hard worker termination or kernel memory containment.

Defaults are 120 seconds whole run, ten seconds per planning call, 512 MiB and a 10% output reserve. CLI flags and parsed scenario budgets combine by taking the smaller ceilings. Before parsing reveals a scenario's own smaller budget, the declared CLI/default bootstrap ceiling applies, and that elapsed loading time still counts. A raw input-file total larger than the memory allowance is rejected before parsing; parsed Python models can require substantially more memory. The materializing JSON loader, snapshot copying, independent validation, individual arithmetic operations and JSON string encoding are not cooperatively preemptible. The independent worker boundary covers these operations.

The worker writes atomic checkpoints only after a consistent event batch and conservation validation, at most once per half second, plus an initial checkpoint. A final result is serialized in bounded batches with reserve-aware checks and atomically replaced. Interrupted writes preserve the previous checkpoint. If the worker is killed, the supervisor publishes the last completed checkpoint using a 64 KiB copy buffer. If parsing never produced a validated world, output is `resource_limit` with null score/metrics and an explicit absence of a feasibility certificate. A checkpoint score covers only its reported `observed_simulation_time`; it does not certify the remaining horizon or absence of shortages.

The adjacent `RESULT.control.json` is authoritative for CLI accounting: elapsed time through result publication and temporary cleanup, effective ceilings, sampled aggregate peak RSS, Windows peak worker-tree commitment when available, enforcement actually established, stream seeds/version, output bytes, and separate time/resident-budget flags. Its utility uses inclusive elapsed time and sampled aggregate RSS. The final small control-metadata write and console notification follow that timestamp; parent interpreter/package startup before CLI entry is also outside it. Worker startup, input loading, validation, simulation, checkpoints, serialization and result publication are included. `status=completed` describes simulation completion; budget flags must also be checked. It is not a strict guarantee that the entire parent command returns by the deadline.

The existing nineteen result metrics keep their units: `execution_seconds` measures the simulation loop and `peak_memory_bytes` the worker lifetime RSS peak. Additional `runtime_statistics`, `uncertainty_statistics`, `control_statistics` and `control_trace` disclose the new scopes and decisions. The result's utility is a pre-publication worker measurement; use the sidecar's separately scoped utility for CLI comparisons. Direct `Simulator.run(AdaptivePlanner(...))` starts its cooperative run guard at simulation entry and excludes earlier caller loading and later caller output. Use the CLI supervisor for the inclusive controlled path.

### Commands

```sh
python -m chronos_nexus simulate examples/minimal.json adaptive.json --horizon 60 --planning-horizon 60 --scheduler adaptive --run-seconds 20 --planning-seconds 1 --memory-mib 512 --planner-seed 23 --outcome-seed 11
python -m chronos_nexus simulate examples/minimal.json fixed.json --horizon 60 --scheduler adaptive --control-mode fixed --fixed-algorithm hybrid --target-quality 75
python -m chronos_nexus simulate examples/minimal.json aware.json --horizon 60 --scheduler greedy --uncertainty aware
python -m chronos_nexus simulate examples/minimal.json nominal.json --horizon 60 --scheduler adaptive --control-mode fixed --fixed-algorithm greedy --uncertainty off
python -m chronos_nexus simulate examples/minimal.json cooperative.json --horizon 60 --scheduler adaptive --limits cooperative
python -m chronos_nexus generate datasets/uncertain-11 --size small --seed 1101 --event-seed 1700
python -m chronos_nexus validate adaptive.json --kind result
python -m benchmarks.phase11 --repeats 8
python -m benchmarks.phase11 --cases construction disruptions --repeats 4 --planning-seconds 0.03 --output benchmarks/phase11-tight-results.json
python -m benchmarks.phase11 --integration --output benchmarks/phase11-integration.json
python -m benchmarks.plot_phase11
```

The scheduler default remains greedy; uncertainty decisions default on for adaptive and off for earlier planners. `--uncertainty aware` is supported by greedy, hybrid and adaptive; the legacy baseline rejects that option explicitly. Fixed profiles use `--scheduler adaptive --control-mode fixed`, so they receive the same controller budget/fallback wrapper. `--allocation off` is honored. Kernel containment does not disable uncertainty; the simulator samples the public model regardless of whether decisions account for it. Exit codes are zero for a completed simulation, three for resource-limited execution and two for invalid input/options. Matplotlib is optional for the report figure only; solver/tests use the standard library.

### Correctness, complexity and measured comparisons

The preservation argument has three parts. Independent keyed domains implement A7 without exposing outcomes. Exact rational convolution matches exhaustive tiny timing enumerations; moving probability mass to later times cannot increase its on-time CDF under the stated conditional model. Finally, controller choice affects only detached candidate generation: independent validation, atomic commitment, runtime occupancy checks and exact conservation remain mandatory. A timeout cannot commit a partly evaluated candidate. Unknown active arrival forecasts do not create certainty. OS termination returns a previously completed snapshot, not the state of an interrupted mutation.

For K steps, D outcomes per edge, B retained timing states and J ancestor jobs, one chain analysis uses O(KBD) convolution transitions plus sorting up to BD times per step, O(KBD log(BD) + J log J) rational operations, and O(JB + BD) working storage. Branch bounds are explicitly inexact. Analyses are repeated for candidate jobs; the shared transition cap bounds attempted work. Computing route preferences additionally scans/sorts the public edge law (cached for up to 128 keys); rational denominator/bit growth is not constant-cost. Feature extraction scans edges, ships, missions and projects plus the bounded prediction cost. Whole-snapshot validation and inherited scheduler/flow/DP complexities from earlier sections still apply; no polynomial bound is claimed for unrestricted integrated search.

Best case still constructs/validates a fallback and computes public features/score; selecting hold avoids subsequent search. Worst cooperative work is limited by the stated caps, but an individual unchecked operation can exceed the time allowance. Persistent memory includes the world, event queue, promises/history, visited ship/edge occurrence counters, bounded caches and traces; bounds on candidates do not bound the entire input or simulation history. Checkpoint encoding and publication cost O(output size); supervisor copy memory is fixed-buffer, while worker result construction/validation can allocate proportional to world/history size. Average behavior is measured rather than assigned a distribution-free complexity.

[Main records](benchmarks/phase11-results.json) contain **160 fresh-process simulations**: four development cases, five policies, eight paired outcome seeds. Every arm receives 0.5 seconds per call, thirty seconds per worker run and 512 MiB, with common outer work caps. World seed is 1101, event seeds 1700–1707, outcome seeds 11000–11007 and independent planner seeds 2300–2307. The route case offers a short unsafe arc and a longer safe corridor; fleet has independent delays/failures and a tight deadline; construction has competing material use; disruptions combines two small components with a block/recovery and a revealed mission. These cases exercise mechanisms and are not the professor's four-scale study or a representative statistical sample.

All 160 completed with exact conservation, consistent dependency indexes, schema round trips, zero rejected plans and no search-budget stops. The table gives mean realized score / median worker-inclusive milliseconds across eight seeds:

| Case | Fixed nominal greedy | Fixed aware fast | Fixed aware greedy | Fixed aware hybrid | Adaptive aware |
|---|---:|---:|---:|---:|---:|
| Risky route | 64.998 / 186.0 | 74.990 / 150.6 | 74.990 / 203.6 | 74.990 / 337.0 | 74.990 / 195.2 |
| Tight fleet | 59.977 / 215.1 | 55.000 / 129.6 | 55.000 / 161.9 | 55.000 / 191.3 | 55.000 / 136.0 |
| Construction conflict | 55.100 / 163.0 | 55.100 / 134.4 | 55.100 / 192.3 | 74.995 / 352.9 | 74.995 / 318.0 |
| Disruptions | 62.033 / 1,030.3 | 58.687 / 509.9 | 62.033 / 822.3 | 63.925 / 1,364.1 | 62.033 / 768.4 |

![Phase 11 measured score, runtime, memory and state comparisons](benchmarks/phase11-comparison.svg)

Reliability selection avoided the unsafe route in this sample, but eight successes do not establish perfect reliability. In the fleet case, the all-member on-time probability was 0.25, below the default 0.5 threshold: aware policies declined work and scored 55, versus nominal greedy's mean 59.977 (range 54.970–74.990). This is a measured regression from conservatism. On construction, adaptive chose joint hybrid and matched fixed hybrid's 74.995. On disruptions it chose greedy/hold and matched fixed greedy, while fixed hybrid gained 1.892 mean score at greater work/time. Adaptive is not universally best.

Fresh-worker peak RSS ranged up to 37.75 MiB. On disruptions, median search states were 8 for fast, 50 for nominal/aware greedy and adaptive, and 100 for hybrid; adaptive's maximum worker peak was 34.67 MiB versus hybrid's 37.75 MiB. Probability transitions are separately recorded in `control.work_uncertainty_states`, not concealed in the route-state metric. Inclusive worker timings cover fixture construction, validated input load, simulation, output round-trip and invariant audits. Fresh-process timings also include interpreter imports/startup and protocol output: for disruptions, adaptive median was 2,294.8 ms versus hybrid 2,866.2 ms. These are different scopes from CLI sidecar timing. The benchmark itself uses cooperative worker controls and a separate 45-second subprocess watchdog, not the CLI Job Object; kernel behavior is tested separately. Timing variation and eight outcomes do not support statistical superiority claims.

[Tight-budget records](benchmarks/phase11-tight-results.json) add **40 runs**, four seeds per policy on construction/disruptions with a 30 ms per-call allowance. They all completed with zero rejected plans and exact conservation; **181 cooperative stops** exercised validated fallback. On construction all policies scored 55.100; adaptive used median 118.4 ms across the whole worker versus fixed aware hybrid 169.8 ms and had two versus twelve search stops. On disruptions, adaptive scored 61.225 in 446.3 ms with nine stops, fixed aware greedy 62.264 in 556.9 ms with 37 stops, and fixed aware hybrid 62.678 in 654.5 ms with 52 stops. Lower effort saved time here at a quality cost. Wall-time cutoffs change the explored prefix and can vary between otherwise seeded repetitions. Defaults were not retuned to hide these outcomes.

Verification includes **35 new tests** for rational distributions, the professor's travel example, independent streams/calibration, cache limits, conservative coarsening, unknown arrivals, safer paths/ships, fleet synchronization/loss, downstream cancellation, event-seed isolation, controller branches, shared nested budgets, rollback, best-so-far retention, output reserves, partial-state conservation, input exhaustion, atomic checkpoint writes, invalid limits, process startup cutoffs, parent memory exhaustion, and native Windows commitment enforcement. The full **288-test suite**, compilation, CLI process/cooperative paths and result validation pass. A 1,500-seed independent-trial check agrees within declared tolerances with survival 0.7 × 0.6 = 0.42 and joint fast/survive probability 0.21; it is a test of the sampler, not empirical calibration to a real universe.

The additional [integration record](benchmarks/phase11-integration.json) uses eight planets, 24 routes with variable durations, four initial missions/ships, eight construction candidates and all twelve event categories. World/event/outcome/planner seeds are 1119/1719/1119/2319; horizon is 180 minutes, forecast window 120 minutes and planning allowance 0.2 seconds. It completed one mission and eight facilities, handled all twelve events, and recorded sixteen cooperative stops with zero rejected plans, exact conservation and a consistent reverse index. Score was 51.102; elapsed setup/load/simulation/output-check time was 4.750 seconds. This is an integration/fallback check, not a scalability or improvement claim. The Phase 12 study follows.

## Phase 12: experiments and optimization

The [experiment harness](benchmarks/phase12.py), [aggregation code](benchmarks/report_phase12.py), and [plotting code](benchmarks/plot_phase12.py) retain raw successes, partial results, exceptions and timing outliers. [Summary JSON](benchmarks/phase12/summary.json) contains all nineteen statistics, precise units/definitions, per-run scopes, complete-run aggregates, variability, and archived attempts. Raw result envelopes, supervisor sidecars, command lines, source/input hashes, stdout and stderr are retained under [scale runs](benchmarks/phase12/scales/) and [adversarial runs](benchmarks/phase12/adversarial/). The [Phase 11 source snapshot](benchmarks/phase12/reference-phase11.zip) and its [hash manifest](benchmarks/phase12/reference-source.json) preserve the implementation before optimization despite the uncommitted worktree. Large generated inputs remain git-ignored; their configurations, byte counts and SHA-256 hashes are in [input manifests](benchmarks/phase12/inputs/).

### Hardware, workloads and measurement boundaries

The [hardware record](benchmarks/phase12/hardware.json) identifies an AMD Ryzen 3 7320U, four physical cores/eight logical processors, Windows 11 build 26200, and 64-bit CPython 3.14.3. Windows reported 6,255,276,032 bytes of visible physical RAM (5.83 GiB), with only about 0.58 GiB available at initial measurement. This was a shared laptop, not an isolated server: power mode, temperature, background load, paging and OS file-cache state were not controlled. Benchmarks launch one measured worker at a time in fresh processes and set `PYTHONHASHSEED=0`; fresh processes do not imply cold filesystem caches. Long interruptions are retained as failures/outliers, not treated as ordinary optimizer throughput.

| Scale | Initial planets | Directed routes | Initial missions | Generated bytes, including events | Generation seconds |
|---|---:|---:|---:|---:|---:|
| Small | 100 | 500 | 50 | 255,580 | 0.174 |
| Medium | 1,000 | 10,000 | 500 | 3,579,345 | 1.714 |
| Large | 10,000 | 100,000 | 5,000 | 36,119,741 | 12.142 |
| Extreme | 100,000 | 1,000,000 | 50,000 | 364,523,737 | 115.304 |

All four bundles were actually generated, and actual CLI solver processes were launched against each complete bundle, including extreme. World/event seeds are 1201/2201. The topology is connected with the generator's ring backbone, extra arcs and wormholes; all seven resources and eight infrastructure categories remain present. Scale runs use a 360-minute simulation horizon, a 120-minute planning window, **30 seconds per command, 0.25 seconds per planning call and 512 MiB**. These are explicitly declared experimental targets, not a claim about hidden competition limits or the application's 120-second default. Small/medium use three paired outcome seeds 3201–3203 and independent planner seeds 4201–4203; large/extreme use one attempt per arm because repeated inability to load/advance would not establish solution-quality variance. Only one generated world is studied per scale; outcome repetitions do not represent independent galaxies.

The timed greedy `seed` baseline disables local improvement and proactive allocation and uses ID-ordered construction. It uses the same loading, repositioning, fuel, occupancy, indivisible cargo and fleet executor as the optimized algorithms. Historical `baseline` records use the older direct-route executor, which lacks the timed scheduler's loading step. They are preserved as historical measurements and are **not** the fair baseline for transport-quality claims. The before/after optimization comparison runs the identical adaptive policy, seeds, budgets and score against the preserved source and the optimized source.

Adversarial fixtures cover competing construction materials, shortage prevention, selective repair across independent corridors, shared capacity, disconnected/oversized/capability-impossible missions, uncertain travel and failures, many competing candidates, and all twelve event categories. Their [frozen inputs](benchmarks/phase12/fixtures/) and [manifest](benchmarks/phase12/cases.json) disclose counts, horizons and policy arms. These are development/mechanism cases rather than held-out galaxies. Ordinary adversarial runs use the same 30-second/512-MiB outer limits with a 0.5-second call allowance. The targeted repair comparison additionally uses equal three-second call allowances for all repair policies; the initial 0.5-second block is retained separately because it starved all policies before creating any assignments. Budgets are never increased for only one arm.

Each raw `statistics` object preserves the existing result schema. Phase 12 adds a separate `reported_statistics` view: its total execution time is measured outside the CLI, from process launch through process exit, including parent/worker startup, loading, simulation, validation, result/sidecar output and console completion. Its memory metric is the supervisor's sampled CLI-parent-plus-worker-tree RSS. The experiment driver, input generation, input hashing and later analysis/plotting are outside those solver scopes. Worker loop time, worker lifetime peak RSS, job peak committed bytes, sidecar elapsed time and budget flags remain separately available. Kernel commitment limits and sampled RSS differ; short-lived memory spikes may evade sampling. The outer harness timeout is thirty seconds beyond the declared run allowance for cleanup, and is a failure guard rather than additional search time. It cannot guarantee timely interruption when host/process execution itself is suspended or stalled.

A complete-horizon comparison requires a successful CLI exit and a completed simulator result. A budget-success claim additionally requires inclusive command time within that run's declared ceiling and the reported resident-memory allowance to be met. Partial scores are retained with their observed minute and excluded from final-score rankings. Input/loading failures have null world-quality metrics, not fabricated zero shortages or perfect survival. The reference code overwrote the partial observed minute during final annotation; aggregation recovers it from the explicit checkpoint/stopping diagnostic, labels that source, and leaves the raw envelope untouched. The production annotation now preserves the actual minute.

### The nineteen required statistics

| Statistic / output key | Definition | Unit |
|---|---|---|
| Civilization score / `civilization_score` | Fixed A9 reward and penalties through the observed minute; only completed horizons enter final-quality aggregates | points |
| Population survival / `population_survival_rate` | One minus deaths divided by all population ever admitted, including revealed additions; one for zero admitted population | fraction |
| Delivered resources / `resources_delivered` | Accepted destination cargo, including useful late deliveries; excludes overflow | resource units, vector by type |
| Shortages / `resource_shortages` | Time-integrated unmet consumption with changing population and rates | resource units, vector by type |
| Waste / `resource_waste` | Production/storage overflow and cargo rejected by destination capacity; destruction losses are separate | resource units, vector by type |
| Completed missions / `completed_missions` | Whole revealed missions completed by deadline, including generated relief | missions |
| Failed missions / `failed_missions` | Failed/expired revealed missions, including relief; unfinished future missions are not prematurely failed in checkpoints | missions |
| Distance / `distance_travelled` | Travelled distance, including partial active legs | distance units |
| Fuel / `fuel_consumed` | Actual fuel burned at edge entry; refueling itself is an internal transfer | fuel units |
| Transport cost / `transportation_cost` | Operating credits for actual travel/repair time plus burned fuel times the fixed fuel price | credits |
| Risk / `total_risk` | Route risk integrated once per occupied spacecraft-minute, including pauses | risk × spacecraft × minutes |
| Graph exploration / `graph_nodes_explored` | Forward routing, heuristic preprocessing and allocation/flow node expansions; repeat visits count again | expansions |
| Candidates / `candidate_solutions_evaluated` | Planner-reported route/schedule/portfolio/evaluation candidates | candidate evaluations |
| States / `states_explored` | Implementation counter for route labels, flow expansions and DP table cells where applicable | algorithm states/cells |
| Search reduction / `search_space_reduction_percent` | `100 * (1 - pruned_states / unpruned_states)` only for a completed, equal-observation paired search with other limits held equal | percent; otherwise null with reason |
| Dynamic events / `dynamic_events_handled` | Applied external professor events; excludes internal arrivals, recovery notifications and forecast wakeups | external events |
| Replanning time / `average_replanning_seconds` | Mean repair + planner + proposal-validation time over finished planning calls | seconds/call |
| Execution time / `execution_seconds` | Phase 12 inclusive process-launch-to-exit elapsed time; raw result also retains its narrower simulation-loop metric | seconds |
| Peak memory / `peak_memory_bytes` | Phase 12 maximum sampled aggregate CLI/worker RSS; raw worker peak and kernel commitment are retained separately | bytes |

The state/candidate counters aggregate different algorithmic units, so they are not a universal measure of equivalent work. Charged DP cells can include cells not yet processed at interruption; a component interrupted before publishing its counters can omit unfinished work. Separate `work_*`, routing, scheduling, flow, infrastructure and control counters expose these boundaries. The reported view uses the declared units consistently, correcting the historical state counter's `candidates` unit label while retaining the original raw envelope. Reduction is therefore measured on completed **same-observation** searches, not inferred from unequal wall-time-truncated simulations that take different actions. Missing measurements remain null. Resource vectors are serialized numerically, while internal conservation uses exact rationals. Mission counts include generated relief; A9's external mission reward denominator excludes it.

### Profile-driven changes

The retained [profiles](benchmarks/phase12/profiles/) show that repeated schema traversal and observation copying dominate important parts of loading and planning. The medium loader's initial profile made 14,033,237 calls in 7.328 seconds; over 1.34 million `get_origin` and `get_args` calls repeatedly rediscovered fixed schemas. The final profile made 4,436,060 calls in 3.420 seconds. This is profiler evidence about the bottleneck, not an unprofiled end-to-end speedup claim. The simulation profiles use the initial-world file and time-limited search, so their different explored prefixes are not fixed-work timing comparisons.

The optimization caches only annotation shapes, type hints and required-field names in bounded 256/128/128-entry caches; it never caches validation of model values. Primitive identity checks avoid expensive typing equality, successful checks avoid building unused error strings, and validation-only dictionary/tuple walks avoid discarded reconstructed containers. Decoding still normalizes JSON arrays, rejects unknown/duplicate fields, enforces finite/strict types and runs every local/cross-record constraint. Nested mappings are revalidated even if callers mutate them after an earlier successful validation.

Observation construction reuses deeply immutable routes/resources/missions/fleets and newly detached location records. Fresh location inventory/startup maps remain independent; cargo, facility effects, schedule fuel and scoring-configuration maps still receive deep copies. This reduces duplicate snapshot allocation without exposing physical state or private futures. Tests mutate nested snapshot maps and verify that another snapshot and the simulator remain unchanged. The optimization changes neither score weights nor candidate rules, and every timed algorithm uses the same optimized schema/snapshot path. Faster execution can permit a longer bounded search prefix; that effect is recorded rather than disguised as identical work.

The [unprofiled loading repetitions](benchmarks/phase12/loading.json) alternate preserved/current source in fresh workers on identical files. Medium median loading time fell from **2.503 to 1.445 seconds** (about 42.3%); the ranges were 2.479–2.510 and 1.422–1.445 seconds. Small medians were 0.168 and 0.117 seconds. These are three repetitions on one host, not a general speedup theorem. The [cache-only intermediate measurements](benchmarks/phase12/loading-cache-only.json) remain available so the development sequence is not hidden.

The [fixed-work snapshot comparison](benchmarks/phase12/snapshots.json) constructs ten observations of the same unchanged simulator per fresh worker. Setup/loading is outside this inner timer. Medium median time fell from **9.993 to 3.779 seconds** (about 62.2%), with ranges 9.960–10.313 and 3.675–3.974; small medians were 0.977 and 0.437 seconds. This is a fixed-work measurement of the combined validation/copy changes, unlike the interrupted simulation profiles. Worker lifetime RSS and total process time are recorded separately; startup noise means an inner-operation improvement need not make every individual short command faster.

### Scale results and failed targets

The retained campaign contains **156 CLI attempts**: 34 scale runs, 96 final adversarial runs, two default-budget exploratory runs and 24 archived earlier attempts. It also contains 78 fresh-process component comparisons, twelve loader repetitions, twelve fixed-work snapshot repetitions, the twelve cache-only intermediate loader measurements and five profiles. Three repetitions support descriptive variability, not significance or generalization claims. The summary includes mean, median, minimum, maximum and sample standard deviation; one-attempt groups have no estimated standard deviation.

| Scale | Policy / implementation | Full horizon / attempts | Observed minute | Median command seconds | Maximum sampled RSS, MiB |
|---|---|---:|---:|---:|---:|
| Small | Adaptive, preserved Phase 11 | 0/3 | 175 | 28.542 | 68.85 |
| Small | Timed greedy seed, optimized | 2/3 | 343–360 | 27.351 | 73.29 |
| Small | Adaptive, optimized | 3/3 | 360 | 20.240 | 71.97 |
| Medium | Adaptive, preserved Phase 11 | 0/3 | 25 | 29.920 | 100.55 |
| Medium | Timed greedy seed, optimized | 0/3 | 15 | 30.862 | 100.93 |
| Medium | Adaptive, optimized | 0/3 | 45 | 29.363 | 92.18 |
| Large | Adaptive, preserved Phase 11 | 0/1 | No validated checkpoint | 31.551 | 261.83 |
| Large | Timed greedy seed, optimized | 0/1 | No validated checkpoint | 30.777 | 268.59 |
| Large | Adaptive, optimized | 0/1 | 0 | 29.092 | 265.08 |
| Extreme | Adaptive, preserved Phase 11 | 0/1 | No validated world | 2.629 | 399.36 |
| Extreme | Timed greedy seed, optimized | 0/1 | No validated world | 3.333 | 402.34 |
| Extreme | Adaptive, optimized | 0/1 | No validated world | 2.084 | 399.39 |

Small optimized adaptive commands took 20.083–21.837 seconds (sample standard deviation 0.971); timed greedy took 26.621–29.405 seconds (standard deviation 1.444). All five completed fair-policy small runs met the inclusive 30-second and sampled-RSS ceilings and scored 47.289. **Completion here is safe fallback, not useful service success:** all three small adaptive runs exhausted their 0.25-second planning allowances on all 33 calls, completed zero missions/facilities, delivered no resources and recorded seven expired/failed missions. Their survival fraction was 0.999964 and resource-security component 0.931539. The preserved adaptive policy stopped at minute 175, so its partial score cannot be compared with the final score. Its lower small peak memory also reflects a shorter simulation history.

Medium optimized adaptive advances farther than the preserved implementation but still reaches only minute 45 of 360. Large optimized adaptive produces a validated initial checkpoint, then exhausts its allowance before advancing. **The medium and large full-horizon targets are unmet.** Extreme actually loads the complete million-route bundle inside the process limit and encounters `MemoryError` before obtaining a validated world. The sampled RSS can remain below 512 MiB because the Windows limit constrains committed memory and an allocation fails before a higher RSS sample. **The extreme memory/solution target is unmet**; rapid failure is not a successful runtime result. Materialized JSON objects, whole-world validation and snapshots remain scalability limits despite bounded search candidates and horizons.

The separate [default-budget pair](benchmarks/phase12/defaults/) gives both policies 120 seconds whole run and ten seconds per call on the same small bundle/seed. Timed greedy stops at minute 70 after 109.075 seconds; adaptive stops at minute 85 after 109.294 seconds, reserving time for output. Neither completes a mission or facility before its checkpoint. Adaptive starts sixteen construction projects, so it is not an entirely idle plan, but their benefits are not yet realized. Maximum sampled RSS is 76.38/74.17 MiB respectively. These single exploratory attempts still miss the horizon and provide no final-quality comparison or variability estimate. More search time per call can reduce simulation progress within a fixed whole-run budget; the fixed-work schema/copy speedups do not establish end-to-end planning adequacy.

![Scale attempts, completion counts, runtime ranges and memory](benchmarks/phase12/scale-comparison.svg)

Failures remain in the published records. One historical direct-baseline small run exited with Windows `WinError 5` while atomically replacing a checkpoint; it produced no Result/sidecar and is classified as an error, with [stderr retained](benchmarks/phase12/scales/small-baseline-2-optimized/stderr.txt). Two construction attempts hit the outer timeout after 1,091.848 and 2,951.517 seconds. The latter had written a completed result and a sidecar reporting 8.795 seconds, but its failed command exit excludes it from successful comparisons. The exact cause of these long host/process interruptions is unknown; neither the wall watchdog nor the outer timeout guarantees prompt execution while the host/process is suspended or stalled. All fifteen construction arms were repeated together, and the original block is retained in [archived attempts](benchmarks/phase12/archive/), not silently deleted or mixed into ordinary timing. Several scale commands also exceeded their nominal inclusive thirty-second ceiling; compliance flags and their actual durations expose this.

### Heuristic, proactive and adaptive comparisons

All 96 final adversarial runs complete within their outer time/RSS ceilings, with zero rejected plans. Every one of the fifteen event-case runs handles all twelve professor event categories. Values below are **mean final score / median inclusive command seconds**, over three paired outcome seeds:

| Case | Timed seed baseline | Greedy components | Joint hybrid, nominal | Adaptive, aware | Fixed hybrid, aware |
|---|---:|---:|---:|---:|---:|
| Construction conflict | 55.100 / 2.744 | 55.100 / 2.967 | 74.995 / 2.875 | 74.995 / 2.911 | 74.995 / 2.813 |
| Shortage prevention | 58.333 / 2.697 | 74.821 / 2.615 | 74.821 / 2.748 | 74.821 / 2.801 | — |
| Shared bottleneck | 72.283 / 2.783 | 72.283 / 2.718 | 72.283 / 3.947 | — | — |
| Uncertain disruptions | 56.331 / 2.864 | 59.957 / 3.113 | 64.135 / 3.081 | 59.957 / 3.327 | 64.135 / 3.598 |
| All twelve events | 51.572 / 4.717 | 51.765 / 11.401 | 51.733 / 16.863 | 51.768 / 8.452 | 51.790 / 16.050 |

Joint construction/transport repair avoids the fixture's material conflict and completes its mission; separately greedy construction consumes the needed cargo. In the shortage fixture, reactive greedy (allocation off) matches the seed score of 58.333, leaves 40 food units of unmet consumption and completes no delivery. Proactive greedy delivers relief, eliminates that shortage and scores 74.821; its median command is 2.615 seconds versus reactive's 2.799. Short-command timing noise precludes claiming that added allocation work is generally faster. The bottleneck scores tie, while hybrid takes more time. All impossible-mission arms return feasible empty schedules, score 55 and incur no transport; bounded search alone is not a general proof of impossibility.

For uncertainty, hybrid's mean 64.135 has range 61.642–67.470 and sample standard deviation 3.004; adaptive/greedy mean 59.957 has range 59.945–59.980 and standard deviation 0.020. Adaptive chooses cheaper work and misses improvements that fixed hybrid finds. On the twelve-event case, adaptive is faster than fixed hybrid but has slightly lower mean quality; nominal hybrid is slower and scores slightly below the greedy components. The fixed hybrid mean is 51.790 (standard deviation 0.057), nominal hybrid 51.733 (0.033), and the other event-case scores are constant across these three runs. Nominal/aware comparisons change the decision policy, while adaptive versus fixed aware holds the probability model and outer ceilings equal. Common keyed exogenous streams avoid future leakage; policies taking different traversals need not experience identical realized trips.

| Twelve-event policy | Score mean ± sample SD | Median time [range], seconds | Maximum RSS, MiB | Median reported states |
|---|---:|---:|---:|---:|
| Seed | 51.572 ± 0 | 4.717 [4.315–4.812] | 61.21 | 159 |
| Greedy | 51.765 ± 0 | 11.401 [11.003–11.443] | 65.81 | 65,173 |
| Hybrid, nominal | 51.733 ± 0.033 | 16.863 [16.388–17.505] | 70.78 | 90,642 |
| Adaptive, aware | 51.768 ± 0 | 8.452 [8.168–8.955] | 64.48 | 94,569 |
| Fixed hybrid, aware | 51.790 ± 0.057 | 16.050 [15.251–16.883] | 71.27 | 150,199 |

These results do not establish universal hybrid or adaptive superiority. On construction, nominal hybrid reports seven states versus greedy's four and uses a maximum 59.17 MiB versus 58.36 MiB. Its first-call incumbent improves from 55.000 through the greedy seed's 55.100 to 74.995 at a median **35.15 ms**, range 24.66–48.87 ms, then plateaus. This is nominal convergence within one observation; later events change the objective/state. The raw traces retain every recorded trial and work counters. The earlier Phase 10 five-rule ablations remain historical evidence with their original implementation/budgets; Phase 12 reruns component, reduction and adaptive/fixed comparisons on the optimized implementation without presenting the older timings as contemporaneous measurements.

![Measured method quality, runtime, explored states and hybrid convergence](benchmarks/phase12/method-comparison.svg)

### Restricted exact references and repair comparisons

[Component records](benchmarks/phase12/components.json) compare three independent twelve-item, integer-budget knapsacks against all 4,096 subsets, and three static one-ship/three-mission scheduling cases against the independent exhaustive scheduler. Each policy/instance has three fresh-process timing repetitions. All exact searches finish. Knapsack costs are integers, budget is 30, and values are exact rationals; scheduling uses the reference's explicitly restricted eight-minute, static-inventory domain. These optima do not certify the interacting civilization problem.

| Component / instance | Exhaustive optimum | Greedy | Bounded improvement | Hybrid | Exact DP |
|---|---:|---:|---:|---:|---:|
| Knapsack 0 | 100 | 100 | 100 | — | 100 |
| Knapsack 1 | 105 | 105 | 105 | — | 105 |
| Knapsack 2 | 91 | 88 | 91 | — | 91 |
| Schedule 0 | 6 | 5 | 6 | 6 | — |
| Schedule 1 | 7 | 6 | 7 | 7 | — |
| Schedule 2 | 8 | 7 | 8 | 8 | — |

Objectives are knapsack benefit units and scheduled mission priority × importance respectively. Scheduling greedy achieves 83.3–87.5% of the optimum here; local improvement and hybrid reach it on all three examples. Knapsack greedy misses three benefit units on instance 2; bounded improvement recovers them. DP charges 372 table cells versus 4,096 exhaustive subsets. Scheduling exhaustive search visits 2,674 states per instance; greedy reports one generated path state and improvement/hybrid 10–13. These counters use different units and omit sorting/validation overhead, so the numerical ratio is not an equivalent-work speedup. Component `seconds` includes branch-specific imports, fixture construction and validation; `process_seconds` additionally includes interpreter startup and JSON protocol output. Component peak memory is fresh-worker lifetime RSS, without the CLI supervisor. All repetitions and scopes remain available rather than mixing them with CLI measurements.

![Restricted exact and heuristic comparisons](benchmarks/phase12/exact-comparison.svg)

The selective-repair fixture has twelve independent corridors and four production decreases at one origin before ships become available. With equal three-second call ceilings, all policies complete twelve missions, handle four external events, incur zero shortages and score 74.880:

| Repair policy | Median command seconds | Range, seconds | Affected-decision validations | Candidate jobs | Reported states |
|---|---:|---:|---:|---:|---:|
| Incremental | 3.714 | 3.601–4.093 | 4 | 1,872 | 156 |
| Full | 9.845 | 9.719–10.860 | 48 | 11,232 | 936 |
| Incremental + path-bound reuse | 4.522 | 4.385–4.587 | 4 | 1,872 | 156 |

Incremental repair retains feasible work and avoids reconsidering eleven independent corridors. The separate reuse arm gets **zero cache hits**, scans 216 edges for signatures and leaves forward/heuristic exploration unchanged; its median time is higher in this sample. Dependency-directed repair helps this locality pattern, while path reuse does not. This does not imply either result for dense interacting changes. The archived 0.5-second block produced no assignments under any policy and is not evidence of repair quality.

The completed same-observation pruning comparison uses 72 competing missions, four hybrid trials, a sixteen-target cap when enabled, and the same ten-second allowance and component limits. Both arms obtain scheduled value 12 and generate 25 path states in every repetition: the required state-reduction statistic is **0%**. Candidate-job checks fall from 360 to 80 (77.8%), but median worker time is 0.375 seconds with reduction versus 0.338 without it. Screening/ranking overhead and timing variability outweigh any saved candidate checks here. Candidate reduction is therefore neither a measured state reduction nor a demonstrated runtime improvement in this case. The simulation-level pair also ties at score 56.308; its changing observations are not used to manufacture a pruning percentage.

### Reproduction

Run from the repository root with Python 3.11+; the recorded interpreter was 3.14.3. Matplotlib is optional and needed only for the final figure command. The solver and experiment harness otherwise use the standard library. Preserve the supplied reference ZIP: it contains the actual pre-optimization implementation, not a reconstruction from the current source. Commands below generate the full four-scale inputs and execute the primary matrix sequentially. The extreme bundle alone uses about 365 MB on disk; parsed models need substantially more memory. Existing recorded runs are skipped. Add `--force` to a scale/adversarial command to archive complete old run directories before rerunning; do not overwrite historical evidence manually.

```sh
python -m benchmarks.phase12 prepare
python -m benchmarks.phase12 scales --scales small medium --policies adaptive --repeats 3 --revision reference
python -m benchmarks.phase12 scales --scales large extreme --policies baseline adaptive --revision reference
python -m benchmarks.phase12 scales --policies baseline adaptive --repeats 3
python -m benchmarks.phase12 scales --policies seed --repeats 3
python -m benchmarks.phase12 adversarial --repeats 3
python -m benchmarks.phase12 adversarial --cases construction --repeats 3 --force
python -m benchmarks.phase12 adversarial --cases repair --repeats 3 --planning-seconds 3 --force
python -m benchmarks.phase12 scales --scales small --policies seed adaptive --repeats 1 --run-seconds 120 --planning-seconds 10 --group defaults
python -m benchmarks.phase12 components --repeats 3
python -m benchmarks.phase12 loading --repeats 3
python -m benchmarks.phase12 loading --kind snapshot --repeats 3
python -m benchmarks.report_phase12
python -m benchmarks.plot_phase12
python -m unittest discover -v
python -m compileall -q chronos_nexus benchmarks tests
git diff --check
```

The construction rerun reproduces the protocol of repeating its entire block after two interrupted attempts; host interruptions themselves are not reproducible inputs. The repair rerun records the explicitly larger, equal per-call allowance and retains the original block in `archive/`. The default-budget pair is a separate exploratory group, not a replacement for failed primary runs. Loading/component commands regenerate their aggregate files; retain the checked-in measurements before repeating those commands if historical timing is needed. Input manifests, immutable source hashes, fixture JSON, seeds, actual command lines and raw outputs make differences auditable. Wall-time cutoffs, OS scheduling and keyed outcomes on policy-dependent traversals can still change the explored prefix and realized actions.

To reproduce the profiling boundaries separately from timed repetitions:

```sh
python -m benchmarks.phase12 profile datasets/phase12/medium/initial.json medium-before --kind load --revision reference
python -m benchmarks.phase12 profile datasets/phase12/medium/initial.json medium-final --kind load --revision optimized
python -m benchmarks.phase12 profile datasets/phase12/small/initial.json simulation-before --kind simulation --revision reference
python -m benchmarks.phase12 profile datasets/phase12/small/initial.json simulation-final --kind simulation --revision optimized
```

Profile files include raw `cProfile` data and ranked call/cumulative-time tables. Simulation profiling omits the bundle's private event file by design; it investigates a bottleneck, while the scale experiments load complete bundles. Profile wall times include instrumentation overhead and must not replace the unprofiled measurements.

### Correctness, complexity and remaining limitations

The optimization preserves the validator's decisions: every field and local/cross-record rule still runs, while schema-derived metadata is memoized independently of instance values. Tests warm caches, mutate nested dictionaries/keys, and require validation to reject them; strict booleans, nonfinite numbers, integer overflow, container decoding and field paths remain covered. Snapshot sharing is restricted to immutable records and newly detached inventories; tests mutate independent snapshots, cargo, startup bundles, construction materials and score maps and verify physical-state isolation. The observed-time annotation fix prevents a valid partial checkpoint from being mislabeled minute zero. Reporting tests prevent partial scores and failed processes with completed checkpoints from entering final-score means, and prevent truncated pairs from claiming a pruning percentage.

For fixed schemas, structural validation still visits every value. Bounded metadata lookup reduces repeated reflection and allocations; it does not improve the asymptotic whole-input traversal or remove existing cross-record checks. The caches have fixed entry ceilings, while snapshot construction still traverses world records and copies mutable values. Its reuse memo itself requires space proportional to the referenced records. Consequently these are measured constant-factor improvements, not a streaming loader or an input-independent memory bound. Existing routing, flow, scheduling, DP and hybrid complexity/guarantee limitations remain unchanged. Profiling identifies where time was spent on this host; it does not prove average-case complexity over unseen galaxies.

The full [test log](benchmarks/phase12/tests.txt) records **300 passing tests** in 31.327 seconds. Compilation and whitespace checks pass. The [artifact audit](benchmarks/phase12/audit.json) validates 155 Result files, confirms all nineteen metric keys and input/source hashes, finds zero rejected-plan diagnostics, verifies monotonic per-call hybrid traces and confirms fifteen runs handling all twelve event categories. The one absent Result is the retained checkpoint publication error. Exact resource conservation is checked inside simulation at consistent boundaries; schema validation alone does not establish it. The [optimized source manifest](benchmarks/phase12/optimized-source.json) records the measured implementation and experiment-file hashes.

The strongest supported outcomes are faster fixed-work loading/snapshots, matching restricted exact references, useful proactive relief and construction repair, and selective repair savings on independent corridors. The study also exposes failed scale targets, search starvation, extra memory/work for hybrid search, unhelpful path reuse and no state reduction in the pruning case. One generated world per scale, three outcomes on small development fixtures, uncontrolled host load, wall-time-dependent search prefixes and local A9 scoring limit generalization. No unseen-competition performance, universal approximation guarantee or hard end-to-end OS deadline is established. The final submission audit follows.

## Phase 13: final submission audit

### Requirement coverage

This audit uses the preserved [professor brief](docs/professor-requirements.txt), the implemented A1–A10 rules, source inspection and saved tests/results. A feature being implemented does not imply that every scale or quality target has been met.

| Requirement | Implementation and evidence | Assessment |
|---|---|---|
| 1. Dynamic weighted graph | `graph.py`, `routing.py`; foundation/routing tests for stable IDs, parallel arcs, paired directions, availability and versions | Implemented |
| 2. Domain entities | `models.py`, `scenario.py`; strict local/cross-record validation; seven resources, fleets, colonies/stations, infrastructure and events | Implemented under explicit project rules |
| 3. Efficient routes | Dijkstra/A*, admissible relaxed bounds, constrained labels; enumerated tiny paths and measured Phase 5/12 comparisons | Implemented; bounded search can miss routes |
| 4. Multiple objectives | Distance/fuel/time/risk weights, reliability constraints/preferences, Pareto search | Implemented; no claim that one scalarization finds every Pareto point |
| 5. Allocation | Own residual min-cost flow; shared proxy capacities, reserve protection, unmet demand and executable reconciliation | Exact restricted relaxation; joint transport heuristic |
| 6. Scheduling | Fuel/refueling/repositioning/loading/capabilities/fleets, shared occupancy, priority/deadline checks and bounded improvement; independent tiny reference | Feasibility checked; no general optimality guarantee |
| 7. Infrastructure | All eight categories, construction times/costs/materials and combined effects; exact integer-budget DP and interacting greedy search | Exact independent cases; interacting heuristic |
| 8. Dynamic changes | All twelve event types and interacting sequences in `test_replanning.py`/`test_simulation.py`; Phase 12 event counts | Implemented |
| 9. Invalid decisions | Reverse object/inventory/promise indexes, changed-constraint replay, stale generation tokens | Implemented; current feasibility rechecked |
| 10. Selective repair | Dependency closure, atomic releases, retained feasible work and opportunity discovery; equal-budget full/incremental comparisons | Implemented; dense overlap/input-wide replay can remove savings |
| 11. Prediction/proactivity | Bounded inventory/rate/promise/completion forecast; professor's 10,000/(700−300)=25-day case; duplicate-request and conservation tests | Implemented; future events unavailable |
| 12. Uncertainty | Keyed independent streams, rational timing convolution, survival-aware decisions, coarsening bounds and failure propagation | Implemented under A7, not an empirically fitted model |
| 13. Different techniques | Own routing, flow, DP, greedy/local search, constraint validation and dependency repair | Exceeds three categories; no external optimizer |
| 14. Original modification | Reviewed PBR urgency, admission, joint repair and effort rules; five-rule ablations and component comparisons | Project contribution specified; no literature novelty claim |
| 15. Theory | Formulation/NP-hardness above; per-algorithm pseudocode, correctness and bounds; summary below | Provided, with exact/heuristic scope separated |
| 16. Increasing scales | Actual four-scale attempts, raw results, hardware/seeds/budgets, repeated comparisons and figures in Phase 12 | Evaluation provided; larger completion targets failed |
| 17. Reduction | Dominance, safe bounds, duplicate elimination, bounded candidates/caches/neighborhoods and separate pruning comparison | Implemented; measured pruning case has 0% state reduction |
| 18. Time/memory budgets | Cooperative work checks, OS worker containment, input/output accounting, checkpoints and explicit resource-limit status | Controls implemented; universal in-budget solution delivery **not achieved** |
| Advanced: meta-optimization | State/size/urgency/uncertainty/quality-gap/budget selection and fixed/adaptive comparison | Implemented; transparent heuristic rules |
| Advanced: hybrid evaluation | Quality, runtime, memory, convergence traces, states and ablations in Phases 10–12 | Provided, including ties/regressions |

The ten requested output groups are represented in [Result](chronos_nexus/output.py): civilization plan, ship assignments, allocation proposals, mission schedules, route selections, construction, shortage forecasts, repair decisions, score and performance statistics. A proposal may remain unmet or unscheduled; the output distinguishes it from completed physical transport. All nineteen required statistics and their units/measurement boundaries are defined in Phase 12. Unavailable measurements are null with reasons. A partial checkpoint's score is not reported as a completed-horizon quality result.

### Consolidated complexity and correctness

The detailed bounds above include implementation costs such as replay, sorting, copies and path prefixes. This summary supplies best cases as well as worst cases. Bounds count arithmetic operations unless stated otherwise; integer/rational bit length, ID length and output volume add cost. Hash-map operations are expected amortized O(1), not adversarial worst-case guarantees. There is no declared random input distribution for a meaningful universal average-case runtime: the repeated medians/ranges in Phases 10–12 are empirical observations.

| Major operation | Best case | Worst case / controlling parameters | Space |
|---|---|---|---|
| Graph construction/update | Build scans V+E records; one availability update takes expected O(1) | Build O(V+E) expected for bounded records; traversing adjacency O(out-degree); paired updates touch both arcs | O(V+E), plus IDs/distributions |
| Load/validate/output | Read/write the supplied bytes; reject at an early invalid field after parsing | Whole JSON materialization plus field/reference traversal and sorting K events: O(input size + K log K) under expected hashing/fixed schemas; output O(serialized size) | Whole input/model/output buffers, not streaming; O(input + output size) |
| Simulation/baseline | Observation/invariant scans even with no chosen action | K stock/death segments cost O(KR); heap dispatch O(log H) per event; per-batch snapshots O(VR+E+S+M+I+A); baseline up to O(MSE) candidates plus validation | World, queue, reservations and growing histories |
| Constrained routing | Same origin/target: constant search after request validation | O(X(L+A log A)+G log G), plus O(V+E) preparation, Pareto filtering up to O(G²), output paths; uncapped label counts can be exponential | O(V+E+reservations+G+path output) |
| Shortage forecast | O(VR) stock/rate scan with no promises | O(VR+M+K log K) for missions/transfers; candidate preprocessing adds the Phase 6 reverse-search/reduction bound | O(VR+M+K), plus retained forecast history |
| Minimum-cost flow | Zero requested flow: O(N+A) network validation/build | O(N+A+U(N+A) log(N+A)); U augmentations bounded by requested integer quantity, hence potentially pseudo-polynomial | O(N+A) |
| Greedy scheduling/local improvement | Observation scan and empty-plan replay | O((I+1)MU) candidate operations, each with bounded path searches, fleet grouping and replay as detailed in Phase 7 | Observation, bounded labels/prefixes, reservations, sixteen bound tables and trial orders |
| Independent tiny scheduler | Empty mission set after domain validation | Exponential order/ship/action enumeration; conservative sum over k of P(M,k)S^k B^(kH), times state-copy/check cost, stopped at state cap | Bounded visited states and copied timelines; not polynomial in unrestricted horizon |
| Exact independent knapsack | O(n) for no selected items; free-only selection can require O(n log n) | O(nB') transitions for capped numeric capacity B'; deterministic output sorting at most O(n log n), so total O(n+nB'+n log n) | O(B') values + O(nB') choice bytes + O(n) selections |
| Interacting construction | Preparation scan if no eligible facilities | For C retained candidates/I trials, O(C log C+(C+I)(C+T(C))) after individual valuation; T is combined timed site replay | Bounded site/subset cache + candidates + one O(R(K+C+1)) replay |
| Incremental repair | Metadata scan with no invalidated jobs; object query visits incident keys | Affected closure/replay Q times, each with input-wide validation; worst Q=J recovers full repair costs; exact bounds in Phase 9 | O(indexed references + dependency links), detached observations and history |
| Timing uncertainty | No active chain: constant chain analysis after context preparation | O(KBD log(BD)+J log J) for K steps, D edge outcomes, B retained timing states and J ancestors; multiplied by analyzed jobs | O(JB+BD) plus bounded caches |
| PBR/controller | At least O(observation size) for features, feasible fallback and evaluation | Repair + construction + at most T+1 component pipelines/rollouts, T≤24; component work/state/candidate caps and cooperative deadlines | Input/history + component workspaces + a constant number of proposals and bounded traces |

For exact knapsack, the transition bound is conventionally written O(nB'); this implementation also sorts selected IDs for deterministic output, which matters in free-only cases. It never rounds fractional costs into an integer budget. For hard process controls, elapsed wall time is a measurement and termination policy, not an algorithmic complexity bound. Interpreter startup, OS scheduling, a blocking operation and final file publication can exceed a tiny requested wall-time ceiling.

The correctness chain is: strict input validation → exact stock/construction accounting → jointly validated reservations and job chains → atomic commitment/release → physical execution checks → validated checkpoints. Flow uses residual conservation, integral bottleneck augmentation and nonnegative reduced costs; DP's include/exclude recurrence proves optimality only for independent items. Tiny independent enumeration checks both. Routing dominance/lower bounds are safe only under their stated compatible-state conditions. Heuristic candidate removal, time caps and local neighborhoods preserve validated incumbents but can lose quality or find no useful action. Independent physical checks remain necessary because realized travel and revealed events can invalidate nominal plans. Tests check rollback, downstream consequences, shared capacity, insufficient supply, construction timing and all event types.

### Final correctness changes and evidence integrity

The final audit adds eleven regression tests in [test_submission.py](tests/test_submission.py) and four corrections within the existing contracts:

1. Finite mission/resource preference weights are combined as exact decimal rationals before bounded normalization. Products such as `1e308 * 1e308` no longer turn an otherwise valid score into NaN, and tiny positive weights no longer underflow into an incorrectly empty demand cohort. The same normalization is used by simulation, rollout, reliability adjustment and scheduling/repair ranking. No A9 coefficient is retuned.
2. JSON integer-conversion and recursion failures become structured `ValidationError`s while preserving duplicate-key errors. Python's decimal-integer conversion has a documented size limit; oversized inputs must not escape as an unclassified internal exception. See the [Python integer conversion limit](https://docs.python.org/3.14/library/stdtypes.html#integer-string-conversion-length-limitation).
3. Nonfinite, nonpositive and boolean per-call planning allowances are rejected before loading, rather than silently being clamped away.
4. Atomic result/metadata replacement retries only recognized transient Windows sharing/access errors, at most four attempts and 0.14 seconds total sleep, with remaining-budget checks. Persistent errors still fail and preserve the prior complete checkpoint; this is not a guarantee against disk failure or a permanent lock.

Phase 12 measurements are not relabeled as version 0.3.0 timings. The [saved Phase 12 source](benchmarks/phase13/phase12-source.zip) was recovered byte-for-byte from unchanged working files and the existing reference archive; every file was verified against the original [optimized manifest](benchmarks/phase12/optimized-source.json). Its [archive/hash receipt](benchmarks/phase13/phase12-source.json) records source digest `f7e715ccf1ad503a99c1d42486cfbd770ed368fd4265b38742c1609c6f7af713`. To reproduce the historical optimized implementation, use those package files with the saved Phase 12 harness/evidence in a separate checkout; ordinary commands against this 0.3.0 tree measure the final corrections instead. Historical results, failed attempts and the original Phase 11 reference remain intact.

### Clean installation and final execution checks

The [installed environment record](benchmarks/phase13/environment.json) confirms CPython 3.14.3 on Windows, package 0.3.0 imported from the new virtual environment's `site-packages`, disabled user-site packages, and only pip 25.3 plus Chronos Nexus installed. The separate build environment uses setuptools 84.2.1, wheel 0.48.0 and packaging 26.3. No external optimizer or test dependency is required. Tests run with `-I` from a directory containing copied tests/examples/harnesses and **no source `chronos_nexus` directory**. The [installed full suite](benchmarks/phase13/installed-tests.txt) passes all **311 tests in 42.129 seconds**; the [workspace suite](benchmarks/phase13/workspace-tests.txt) independently passes all **311 in 33.896 seconds**. These are suite timings, not comparable optimizer benchmarks.

The [verification harness](benchmarks/phase13.py) exercises 29 distinct CLI cases: version, validation, inspection, normalization/round-trip validation, four routing algorithms, five minimal simulations, nine new-seed simulations, three budget failures and three malformed-input/invalid-limit cases. The first [verification record](benchmarks/phase13/verification.json) has 28/29 expected outcomes. During a tool/host stall, disconnected/hybrid reports an outer timeout after **855.942 seconds**, an independent watchdog elapsed time of 851.194 seconds and a valid minute-zero checkpoint with `time_budget_met=false`. The precise host cause was not established. The entire disconnected three-policy block was preserved and [repeated](benchmarks/phase13/disconnected-repeat.json): 3/3 expected outcomes. Thus 31/32 recorded attempts meet their expected exit/output checks, and every distinct case has a passing attempt. The failed attempt remains part of the evidence; it is not a budget-compliant run.

Each new input has twelve initial planets, 36 routes, six missions, four ships, twelve events and eight facilities. World/event seeds are 13001–13003/23001–23003 for connected, disconnected and bottleneck; outcome/planner seeds are 33001–33003/43001–43003. Frozen inputs and hashes are under [fixtures](benchmarks/phase13/fixtures/) and [inputs.json](benchmarks/phase13/inputs.json). Each policy gets 30 seconds, 512 MiB, 0.5 seconds per call, a 120-minute planning window and a 180-minute simulation horizon. Runs are sequential. These are new generator seeds, **not hidden official test data**, and single-run verification does not estimate variability.

| New-seed case | Policy | Realized score | Completed missions, including relief | Whole CLI process seconds |
|---|---|---:|---:|---:|
| Connected | Greedy | 52.409 | 0 | 12.577 |
| Connected | Hybrid | 57.452 | 2 | 17.302 |
| Connected | Adaptive | 52.417 | 0 | 11.141 |
| Disconnected, repeated block | Greedy | 45.599 | 0 | 12.078 |
| Disconnected, repeated block | Hybrid | 45.867 | 5 | 20.487 |
| Disconnected, repeated block | Adaptive | 45.778 | 3 | 13.368 |
| Bottleneck | Greedy | 47.290 | 0 | 12.484 |
| Bottleneck | Hybrid | 47.876 | 3 | 17.786 |
| Bottleneck | Adaptive | 47.747 | 2 | 11.086 |

All nine displayed runs finish minute 180, handle all twelve events, publish schema-valid results without rejected-plan diagnostics, and report their 30-second/512-MiB limits met. Process timing here includes interpreter startup and return to the harness; `.control.json` separately starts at CLI entry and ends at publication. The larger Phase 12 runs remain the scale evidence. This small verification table is not evidence that final corrections solved the larger performance failures.

Expected resource-limit cases return exit 3: 0.001 seconds prevents useful worker startup; 0.001 MiB is already below supervisor memory; a two-MiB input exceeds the one-MiB cooperative raw-input ceiling. The first two cannot satisfy their deliberately impossible physical limits and correctly report noncompliance rather than a successful feasible solution. Duplicate JSON keys, a 5,000-digit integer and a NaN planning allowance return exit 2 with concise validation errors and no traceback. Permanent output locks remain errors; regression tests separately verify bounded retry and preservation of the old checkpoint.

Build failures are also disclosed. The initial pip frontend attempt failed while creating a wheel in its temporary path; an escalated retry encountered a leftover build directory. The exact first failure cause was not established. That directory was preserved, and the declared setuptools PEP 517 backend successfully built into a short workspace-local output directory. The wheel was then installed offline into the clean runtime environment. [Build attempts](benchmarks/phase13/build-attempts.json), [wheel log](benchmarks/phase13/build-wheel.txt) and the final [artifact audit](benchmarks/phase13/audit.json) retain the outcome and hashes. The source distribution includes the README, source, tests, examples, original brief and experimental evidence; the wheel contains runtime code and package metadata. Build environments/generated large datasets are excluded.

The tested Windows reproduction procedure, starting with unused environment/output directories, is:

```powershell
python -m venv datasets/phase13/build-env
.\datasets\phase13\build-env\Scripts\python.exe -m pip install "setuptools==84.2.1" "wheel==0.48.0" "packaging==26.3"
.\datasets\phase13\build-env\Scripts\python.exe -c "from setuptools.build_meta import build_wheel; print(build_wheel('datasets/phase13/wheels'))"
python -m venv datasets/phase13/runtime-env
.\datasets\phase13\runtime-env\Scripts\python.exe -m pip install --no-index --no-deps datasets/phase13/wheels/chronos_nexus-0.3.0-py3-none-any.whl
python -m benchmarks.phase13 unit
python -m benchmarks.phase13 verify
# Only to repeat a disclosed interrupted case, archiving its entire prior block:
python -m benchmarks.phase13 repeat --case disconnected
python -m benchmarks.phase13 audit
python -m compileall -q chronos_nexus benchmarks tests
git diff --check
```

The harness refuses to overwrite an existing per-case record; retain the supplied evidence and run a fresh verification checkout, or use the explicit block-repeat command. A repeat does not erase the original `verification.json`. For another interpreter/platform, pass `--python` with that environment's Python executable; its support is unverified until the same checks actually pass there. Optional standard installation remains `python -m pip install .`; on this host the successful clean build specifically used the backend command shown above.

### Conclusions and submission readiness

The source, tests, executable CLI, report, raw experiments, graphs and reproduction commands form a reviewable submission. The implementation integrates more than three algorithmic techniques, states exact subproblem guarantees, preserves execution feasibility through independent checks, and presents a specified original hybrid with measured successes and failures. The final corrections improve input handling, normalized scoring and checkpoint resilience without changing the approved domain mechanics or tuning away failed comparisons.

In the archived runs, medium and large stopped early, extreme exhausted the memory limit during loading, and small-scale decisions delivered little useful work. The follow-up below revisits those measurements. The original pruning and path-reuse comparisons showed no measured benefit under their stated conditions. A7 assumes independent per-traversal failures and declared discrete travel laws. Unknown recovery times can leave active operations waiting indefinitely.

The original 0.3.0 clean-install audit ran on Windows 11 with CPython 3.14.3. Host suspension, blocking output, and persistent storage failures can still prevent timely publication. The professor has yet to supply a hidden evaluation interface or official scoring coefficients. The reported scores use the published local scoring model.

### Submission scale follow-up

Version 0.3.1 reads large scenario arrays incrementally and validates each decoded field and each cross-record reference. Above 64 MiB, the adaptive CLI stores routes in fixed-width rows with an outgoing adjacency index when the input permits it. Reciprocal arcs, travel distributions and numeric exceptions retain their validated model records. The common normalized route layout has a specialized reader. Other layouts use the regular schema decoder. Private discoveries use a separate validation map until their event time.

At 64 or more starting locations the adaptive controller chooses a fixed neighborhood from initially visible ships, facilities and outgoing routes. It admits at most seven sites, 32 routes, four independently usable spacecraft and eight facilities. It prefers a site with an independent ship and a construction opportunity, ranks neighboring sites by the same rule, and fills remaining project coverage when possible. The scheduler validates a construction incumbent before searching for executable transport. Explicit exact-DP requests retain the full candidate universe. Restricted actions can miss remote emergencies, coordinated fleets and globally valuable work. Unserved missions still expire and contribute to the global score.

The simulator advances admitted sites at each event. Elsewhere it integrates to the event minute before changing population, rates or resource availability, and settles all sites before global observation, conservation checks and result publication. With constant population, cumulative unmet demand follows from stock exhaustion and the time integral of the largest essential shortage fraction. If a death changes demand, the integrator returns to the coupled boundary calculation. This preserves whole-galaxy accounting while reducing repeated site scans. Graph storage grows as O(V + E), with additional space for exceptional rows. Outside-region settlement takes O(R log R) per site for a fixed-population interval with R resource types, plus the cost of any death-boundary integration. Input validation, checkpoints and the final list of mission outcomes still scale with the full input.

These six sequential attempts use the Phase 12 worlds and private event streams (seeds 1201 and 2201), outcome seed 3201, planner seed 4201, a 360-minute horizon, a 120-minute forecast and 512 MiB. The 30-second series allows 0.25 seconds per planning call. The 120-second series allows 10 seconds per call. Wall time starts before launching the CLI and includes startup, raw input, simulation and output. Resident memory is the supervisor's peak sampled process-tree total. The Windows worker also has a kernel commitment limit. Dataset generation, independent result validation and archiving take place outside this timing boundary. The OS file cache and machine load were uncontrolled. Each row is one attempt. [Hardware and interpreter](benchmarks/scale-followup/hardware.json) · [runtime source hashes](benchmarks/scale-followup/source.json).

| Input and budget | Verified minute | Wall seconds | Peak MiB | Completed / failed missions | Delivered units | Facilities completed | Score |
|---|---:|---:|---:|---:|---|---:|---:|
| [Small, 30 s](benchmarks/scale-followup/small-30.json) | 360 | 3.51 | 59.20 | 1 / 7 | 26 construction materials | 2 | 47.296 |
| [Medium, 30 s](benchmarks/scale-followup/medium-30.json) | 360 | 8.27 | 79.84 | 1 / 21 | 15 water | 2 | 47.387 |
| [Large, 30 s](benchmarks/scale-followup/large-30.json) | 360 | 21.88 | 148.67 | 1 / 122 | 95 construction materials | 3 | 47.345 |
| [Extreme, 30 s](benchmarks/scale-followup/extreme-30.json) | — | 30.39 | 290.48 | — | — | — | — |
| [Small, 120 s](benchmarks/scale-followup/small-120.json) | 360 | 2.56 | 59.17 | 1 / 7 | 26 construction materials | 2 | 47.296 |
| [Extreme, 120 s](benchmarks/scale-followup/extreme-120.json) | 360 | 88.21 | 449.07 | 1 / 1,151 | 82 energy | 1 | 47.354 |

The extreme world contained 100,000 planets, one million routes and 50,000 initial missions. The 120-second attempt processed all 71 external events due within the horizon, passed conservation, and published a validated result. The 30-second watchdog stopped the worker before a world checkpoint was available. Each completed run used six initial sites for planning and the full world for scoring. Completing one mission per run shows that transport executes at each scale. The failed missions and unserved demand also show the quality cost of this reduction. One seed provides no estimate of performance across hidden galaxies. The [raw archives](benchmarks/scale-followup) contain the complete result, control sidecar, stdout and stderr for each attempt, including the deadline failure.

The 0.3.1 wheel passed all 316 tests in 37.150 seconds on a clean Windows CPython 3.14.3 installation outside the source tree. The workspace run passed the same 316 tests in 31.437 seconds. The installed CLI also processed a new-seed scenario and emitted a schema-valid resource-limit result for a 1 ms deadline. Separate installed-package jobs passed on Ubuntu and Windows for each of Python 3.11, 3.12, 3.13 and 3.14. The Windows kernel-specific test is skipped on Ubuntu. The scale timings above were measured only on the recorded Windows host. [Installed test log](benchmarks/scale-followup/installed-tests.txt) · [environment, smoke checks and SHA-256 hashes](benchmarks/scale-followup/installation.json) · [verified CI matrix](https://github.com/andiarifi77/chronos-nexus/actions/runs/45027189796).

The [wheel](benchmarks/scale-followup/artifacts/chronos_nexus-0.3.1-py3-none-any.whl) installs offline with `python -m pip install --no-index --no-deps benchmarks/scale-followup/artifacts/chronos_nexus-0.3.1-py3-none-any.whl`. The [source distribution](benchmarks/scale-followup/artifacts/chronos_nexus-0.3.1.tar.gz) includes the professor brief, tests, benchmark inputs retained as fixtures, and experimental results.

To repeat the scale measurements from the repository root, use a fresh output directory. The generator command below supplies the same public and private seeds used in the saved manifests. The harness verifies their hashes before launching each process.

```sh
python -m chronos_nexus generate datasets/phase12/small --size small --seed 1201 --event-seed 2201
python -m chronos_nexus generate datasets/phase12/medium --size medium --seed 1201 --event-seed 2201
python -m chronos_nexus generate datasets/phase12/large --size large --seed 1201 --event-seed 2201
python -m chronos_nexus generate datasets/phase12/extreme --size extreme --seed 1201 --event-seed 2201
python -m benchmarks.scale_followup --output datasets/repeated-scale-audit
```

### Sources and attribution

The implementation and application-specific bounds are derived from the source in this repository. The following primary materials were actually consulted for the final report; no external solver code or claimed unpublished optimal solution is used:

- [Original professor requirements](docs/professor-requirements.txt): task, inventories, scales, statistics and deliverables.
- [MIT 6.006, Lecture 13: Dijkstra](https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/d819e7f4568aced8d5b59e03db6c7b67_MIT6_006S20_lec13.pdf), Demaine/Ku/Solomon, Spring 2020: nonnegative shortest-path invariant and priority-queue analysis. Our constrained multilabel search has additional costs and does not inherit the scalar bound unchanged.
- [MIT 6.854, Minimum Cost Flow](https://ocw.mit.edu/courses/6-854j-advanced-algorithms-fall-2005/b0e838a7bc121b8afd86080ce4341f63_mincostflow.pdf), lecture by David Karger, notes by Wendy Chang, dated 2004 and distributed in the Fall 2005 course: residual shortest augmentation and reduced-cost potentials. Capacity scaling from those notes is not claimed as implemented.
- [MIT 6.006, Lecture 18: Pseudopolynomial algorithms](https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/mit6_006s20_lec18.pdf) and [Lecture 19: Complexity](https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/fda666a4db1dc65b3d71be08115502bd_MIT6_006S20_lec19.pdf), Spring 2020: numeric-budget DP and reduction terminology.
- [Python 3.14 venv documentation](https://docs.python.org/3.14/library/venv.html) and [PyPA packaging guide](https://packaging.python.org/en/latest/tutorials/packaging-projects/): isolated installation, build metadata and distributions. Build tools are separate from runtime dependencies.
- [Microsoft Job Object extended limits](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information): Windows process/job committed-memory limits. Sampled resident memory remains a separate measurement, not the kernel commitment counter.

PBR combines established algorithms with the explicitly reviewed project rules; it is an original project modification, not a claim to have invented Dijkstra, min-cost flow, dynamic programming, local search, or a new universally superior optimization family.
