# Chronos Nexus

Python design and analysis of algorithms project for autonomous interstellar civilization planning.

**Status: Phase 8 implemented and verified.** The package includes validated models, dynamic graphs, seeded datasets, simulation, constrained routing, shortage forecasts, minimum-cost allocation, constraint-aware spacecraft scheduling, and horizon-based infrastructure selection. Infrastructure uses exact integer-budget DP for certified independent cases and bounded greedy improvement for interacting cases. Phase 9 and subsequent phases remain pending.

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

Verified on Python 3.14.3: 186 unittest tests pass, including the previous 155 tests and 31 infrastructure tests. Package installation is optional and has not been exercised in a clean environment; that is a Phase 13 check.

## Simulation and baseline

`simulate` accepts a scenario file or a generated bundle directory. For a bundle it reads private events inside the simulator, not inside the planner. `--horizon` overrides the simulation minutes; `--outcome-seed` controls simulator-only travel/failure draws (default zero). The output is a validated Result containing assignments/routes, allocations, mission outcomes, construction/refueling records, predicted shortages, generated transport requests, allocation demand snapshots, replanning records, score components, accounting, and all 19 required metric keys. An outcome of `completed` means the simulation finished, not that every mission succeeded.

```sh
python -m chronos_nexus simulate datasets/small-42 simulation-result.json --horizon 180 --outcome-seed 0
```

Implementation: [simulation.py](chronos_nexus/simulation.py), [accounting.py](chronos_nexus/accounting.py), [planning.py](chronos_nexus/planning.py), [simulation_metrics.py](chronos_nexus/simulation_metrics.py). The preserved baseline sorts revealed missions by priority, importance, deadline and ID, tries ships already at the origin, validates combined proposals, starts affordable infrastructure in ID order, and refuels eligible ships. Phase 6 adds forecasting/allocation to that baseline. Select it with `--scheduler baseline --infrastructure id`; add `--allocation off` for Phase 5 behavior or `--routing direct --allocation off` for the original direct-arc reference. The CLI now defaults to the Phase 7 greedy scheduler with Phase 8 infrastructure selection. Its timed path search additionally handles repositioning, loading, intermediate refueling, waiting and fleets. Coordinated members cannot be assigned independently.

Operational validation checks world version, timing, availability/deadlines, capabilities, indivisible cargo, fuel, stock, route continuity/availability, half-open capacity intervals, construction budget/materials, and refueling. Proposals are validated together before commit. The earlier baseline supports one outstanding assignment per ship; Phase 7 supports ordered job chains with explicit dependencies and timed fuel transfers. Future withdrawals reserve current supplies conservatively; future production or deliveries do not fund new withdrawals. Cancellation releases unstarted promises without changing physical stock. Execution rechecks physical availability, fuel, loading stock and occupancy. Delayed or paused ships retain occupancy; conflicting or dependent unstarted work is invalidated instead of overbooking. In-flight commitments continue after deadline failure, and accepted late cargo still counts as delivered resources.

Event processing: integrate the prior interval; apply external events/recoveries in stable ID order; process releases, arrivals and construction completions; expire deadlines; call the planner once; then execute committed departures. Arrivals exactly at deadlines succeed, while same-time destruction precedes arrival. Blocked routes prevent entry but do not teleport ships already travelling. Overlapping blocks remain until all blocking causes clear. Mechanical failures pause progress while retaining cargo and occupancy. Baseline world-event repair cancels all unstarted commitments; selective dependency repair is Phase 9. New events and failures use the 12 schema variants; implementing their reference physical effects here does not implement Phase 9 optimization.

Inventory integration uses exact rational balances (fractional internal remainders; integer transfers). It splits at stock exhaustion, storage saturation, and the next integer death. Between boundaries production, consumption, shortage, overflow and mortality rates are constant. Population losses immediately change per-person consumption. Global conservation is checked exactly at run completion: initial + introduced + produced = remaining site stocks/cargo/tanks + consumed + materials + waste + destruction losses. Refueling is an internal stock-to-tank transfer; fuel burn and cargo/tank destruction are distinct. Negative facility rate adjustments that exceed remaining rates after intervening world changes are clamped at zero and reported in diagnostics. Effects begin only at construction completion.

Planner observations are detached snapshots containing revealed missions, observed world state, nominal commitments and reservations. They exclude event streams, future recoveries, RNG state/seeds, sampled durations, and actual future arrival timestamps. Snapshot dictionary mutation cannot alter physical state. Stale private arrival events are removed without waking the planner. This is an in-process API boundary for cooperating planners, not a sandbox against hostile code inspecting process memory/files.

Metric definitions: deliveries/shortages/waste are resource vectors; fuel burn is integer units; distance includes partial active legs; risk integrates route risk over occupied ship-minutes including repair pauses; transport cost includes operating time and fuel price. The provisional specification A9 score and its components are implemented. Search states include routing/scheduling labels and flow-search expansions; graph nodes explored includes routing, heuristic preprocessing, scheduling, allocation candidate exploration, and flow-network expansions. `routing_statistics`, `allocation_statistics` and `scheduling_statistics` separate these costs. The direct baseline with allocation disabled performs no graph search. Search reduction is null with a reason until a comparable unpruned run exists. Average replanning time includes all planning/validation calls. Execution time currently covers the simulation run, excluding CLI loading and output serialization; peak memory is OS-reported process lifetime peak resident memory. Local evaluation utility uses these same measurement scopes. Full-run limits, accounting boundaries, and adaptive enforcement are Phase 11 work, so this phase makes no budget-compliance claim.

Correctness argument: valid atomic proposals cannot overdraw shared initial promises; physical entry checks enforce capacity independently of estimates; each integration segment applies matching accounting debits/credits until the next rate boundary. Tests exercise these invariants with exact hand calculations, deliberate infeasible proposals, delays, event batches, interrupted travel, and identical observed histories with different private futures. The 60-minute minimal example completes one mission, burns 25 fuel units, travels 15 distance units, and produces a valid result (score approximately 74.821 under its consumption rules). Tiny generated runs execute all event categories and verify exact conservation. These are correctness checks, not scalability experiments.

Complexity: with B event batches, K total per-site stock/death integration segments and R resource types, accounting costs O(KR) rational operations; rational bit sizes also affect cost. Heap dispatch costs O(log H) per event for heap size H. Snapshot construction costs O(VR+E+S+M+I+A) per batch for sites, edges, ships, missions, infrastructure and commitments. Validation uses an interval endpoint sort per proposed leg, up to O(L A log A) for L legs and A existing/new reservations, plus model and resource checks. Baseline examines up to O(MSE) direct-arc candidates in the worst case, each with combined validation; best cases skip unavailable work but still build the snapshot. No distribution-free average-case bound is claimed. Memory includes world state, queued events, reservations and retained histories: O(VR+E+S+M+I+H+A), plus rational bit sizes. This reference simulator prioritizes correctness; large-scale profiling and faster indexing are still required.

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

Core routing and minimum-cost flow algorithms are implemented directly in Python; later optimizers remain pending. External solvers may be optional verification references, not the submitted optimization engine. Proposed originality is not yet established. No global optimality or extreme-scale performance is claimed.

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

The graph construction is reproduced in `test_astar_accounts_for_preprocessing`. A* reduces forward expansions here but performs extra heuristic work; this is not a general performance advantage or a large-scale benchmark. The Phase 5 16-planet/64-route generated 60-minute bounded simulation completed with exact resource conservation, four route queries and three explicitly incomplete searches; it completed zero deliveries within that short horizon. Full comparative quality/scalability experiments remain Phase 12.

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

Candidate preprocessing still scans the input graph. A conservative per-resource bound is O((V+E) log(V+E) + E log L + V log D) for reverse search, retaining at most L arcs and D demands; snapshot/index memory remains O(VR+E+M+K). The existing scheduler's routing/validation cost is additional. Retaining forecast/report snapshots can add O(BVR) output/history space over B planning calls. Large-scale profiling and budget enforcement remain later work.

The 37 new tests include 40 seeded small networks checked against exhaustive integral flows, 12 transportation instances checked by exhaustive assignment enumeration, the known flow cost 14, residual reassignment, rational costs, disconnected graphs, insufficient supply, risk/waste tradeoffs, different resource volumes sharing a bottleneck, reserves after simultaneous construction, storage, duplicate suppression, public wakeups, private-future independence, and exact simulator conservation.

Local Python 3.14.3 smoke comparison uses `tests.test_allocation.famine()`: 30 minutes, donor food 100, receiver food 20, consumption one/minute, one deterministic ten-minute ship trip, no external missions. Median of nine runs, simulator execution scope (excluding construction/loading/serialization):

| Policy | Food delivered | Food shortage | Transport credits | Score | Median ms |
|---|---:|---:|---:|---:|---:|
| Baseline, allocation off | 0 | 10 | 0 | 66.667 | 2.050 |
| Flow, zero extra reserve | 10 | 0 | 35 | 74.821 | 10.618 |

A separate 66-node, 1,088-arc transportation network (32 suppliers/receivers, ten units each, complete bipartite arcs of capacity five, `Random(606).randrange(1,51)` costs) sent 320 units at cost 960 in 64 augmentations and 4,224 expansions; median of nine solver calls was 313.050 ms. A 16-planet/64-route seed-606 generated shortage scenario also ran for 360 simulated minutes with events, bounded routing and exact conservation, producing 21 requests with zero rejected proposals. These small checks establish behavior and expose overhead; they are not scalability, global-quality or competition-budget claims. Full comparisons remain Phase 12.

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

The path search orders labels by arrival time, then nominal operating/fuel cost, then remaining fuel. Labels retain location, time, per-member fuel, resource withdrawals and their latest times, and the step prefix. Travel may wait until a conflicting half-open reservation ends. Refueling considers full-tank and next-edge-deficit amounts, so the heuristic does not enumerate every possible refill amount. Reverse shortest travel times, relaxing refueling time and reservations, safely prune states whose remaining nominal travel alone misses the deadline. These bounds include wormholes and cannot assume geometric distance. Graph indexes are shared within a planning call; at most 16 bound tables are retained, and all are discarded at the next observation.

Defaults consider at most 64 missions and 32 ship/fleet units, 1,500 expanded and 4,000 generated states per path query, and 12 alternative mission orders. Allocation candidates also fit the remaining mission-candidate budget. These caps and greedy fleet partitions can miss feasible or better schedules. Local improvement searches a bounded neighborhood of the initial order, not all orders; there is no approximation ratio or local/global optimality claim. Stock, capability, capacity and deadline rejection is distinct from exhausting a search limit. `scheduling_statistics` reports candidates, search/preprocessing work, truncations, improvement trials, accepted moves and rollbacks.

Phase 7 reconciles allocation before creating new missions: a relaxed flow quantity becomes a registered proactive request only if the selected, validated schedule can execute the whole request. Ships may reposition to its donor. Remaining quantities are reported as unmet; they do not create repeated deadlines for unschedulable new missions. Existing pending requests and in-flight promises continue to suppress duplicates. New request sizing defines separate atomic missions from allocation proposals; it never divides an existing mission. Generated missions remain excluded from the exogenous success/failure score denominator.

### Validation, atomic replacement and correctness

The replay validator does not call the scheduler's path search. It reconstructs ship position/time, fuel, cargo and fleet membership, checks each step's duration and continuity, checks capabilities and whole mission quantities, and combines all shared route intervals. It independently replays nominal receiving storage, rejecting new deliveries that would overflow. Withdrawals share one conservative ledger: current available stock must cover all new quantities plus consumption through the latest relevant withdrawal, including retained future commitments. Production and incoming deliveries are not credited as funding. This prevents an early new job from spending a later retained job's consumption buffer.

For replacement, compute the transitive closure of dependent unstarted jobs. Only a detached view releases their inventory and route reservations. Validate the complete replacement against the retained commitments first; any error leaves physical stock, statuses, pending jobs and reservations unchanged. On success, release the entire closure and install new reservations in the same simulator submission. Active jobs cannot be roots of a cancellation. Generation tokens make old start/completion events inert after replacement. Delayed preparation or travel invalidates dependent unstarted work when the delay becomes observable; private sampled arrival times are not disclosed in advance. External-event repair remains the earlier conservative policy, with selective optimization deferred to Phase 9.

Inductively, each accepted job starts from the previous accepted ship state, preserves individual fuel/cargo bounds, and adds only jointly feasible stock and occupancy promises. The replay check establishes nominal feasibility of the complete accepted schedule under its fixed observed-state assumptions. Physical execution separately checks loading/refueling stock and route entry, retains actual occupancy during delays/pauses, and records losses, overflow and late deliveries in the exact conservation ledger. An invalid or non-improving local trial cannot alter the incumbent because all trial state is detached. These arguments establish feasibility and rollback behavior, not future success under disruptions or optimal scheduling quality.

### Exact reference and complexity

`exact_schedule(observation, max_states=500000)` independently enumerates mission orders, ship choices, integer waits, finite route walks, loading and every integer refuel amount. It maintains its own per-minute occupancy and stock calculations and never calls the heuristic path search or operational validator. Complete results optimize the same scheduling utility. The supported reference domain is explicit: at most four sites, four missions, two ships, twelve remaining minutes, tank capacities at most six, static production/consumption rates of zero, no construction, no coordinated fleets, and no existing busy ships/reservations. It evaluates nominal travel. Unsupported inputs are rejected. Reaching the state cap returns the best feasible incumbent with `complete=false`, not a claimed optimum.

For M candidate missions, U ship/fleet units and I local trials, construction evaluates O((I+1)MU) job candidates, including a constant number of fleet-partition variants. Each candidate uses up to two bounded path queries plus full replay; endpoint matching and fleet packing add up to O(MF) work per candidate for largest fleet size F. With X expanded labels, maximum out-degree delta, Q generated labels, D retained path length, K withdrawal keys and A existing reservations, a conservative path-query bound is O(X*delta*(F + K + A² log(A+2)) + Q*(D+K+log(Q+2))), plus graph/bound preparation. The A² term accounts for trying reservation-end departure times and sorting intervals for each trial. A reverse-bound computation is O((V+E) log(V+E)); cache reuse avoids rebuilding it for identical relaxed queries. These are arithmetic-operation counts; rational bit sizes add cost.

For L total candidate steps, replay costs include O(VR+E+S+M), resource-event sorting, and O(L*(A+L) log(A+L+2)) occupancy checking. Dependency closure itself is O(J+D_p) for J pending jobs and D_p predecessor links, followed by reservation filtering and inventory reconstruction. Capped optimization does not remove these input-wide costs. Search storage is O(VR+E+CV + Q*(D+K+F) + A+L+IM), for at most C=16 cached bounds, in addition to retained simulation/output histories. Immutable inventory records are shared between trial ledgers; only withdrawal counters are copied, and construction retains only its best candidate state.

Best-case scheduling still scans the observation and validates an empty plan; a path already at its destination needs constant search work after preparation. Worst-case work is governed by the explicit candidate/state caps and the replay costs above. Average behavior depends on routes, deadlines, fleet sizes and contention; measurements replace a distribution-free average claim. General scheduling includes routing/assignment and selection subproblems and is NP-hard. The tiny reference has exponential order/path growth: a conservative bound sums `P(M,k) * S^k * B^(kH)` over scheduled job counts k, with B possible minute/action branches and H the tiny horizon, plus state-copy/check costs. Its caps are essential for practical use. Full process time/memory enforcement remains Phase 11.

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

For n independent items and numeric capacity B', DP uses O(nB') rational operations, O(B') rational values, and O(nB') choice bytes plus row overhead. Input processing costs O(n), including free items; thus empty/free-only cases take O(n) time and avoid a budget-sized table. The bound is pseudo-polynomial in credit magnitude, not polynomial in its bit length. Fraction numerator/denominator sizes add arithmetic cost. The two-million-cell cap bounds DP work/storage rather than the entire process.

Valuation also matters. With R resources at a site, K existing transfers/completions/withdrawals there, and q proposed projects there, a conservative site-evaluation bound is O(R(K+q+1) log(K+q+2)) rational operations, including sorting and completion replay. For at most q affected sites, let T(q) bound their summed replay costs plus grouping/cost checks. Initial preparation scans inventories, projects and public commitments; individual valuation costs O(n*T(1)). For C retained heuristic candidates and I allowed trials, search costs O(C log C + (C+I)*(C+T(C))). The quadratic part includes repeated subset cost sums; C defaults to 256 and I to 96. Site-value caching helps repeated trials but does not improve this worst-case claim. At most 512 cached site/subset keys are retained per planning call, each with at most C IDs and one scalar value. Additional storage includes the observation indexes, retained candidates, and one replay timeline of size O(R(K+C+1)); caches do not survive the planning call. Known completion batches add corresponding rate events to prediction/receiving checks. Best cases have no eligible projects; average behavior depends on effects and contention and is measured rather than assigned a distribution-free bound. Whole-run resource-budget enforcement remains Phase 11.

The complete suite passes 186 tests, including 31 new Phase 8 tests. Eighty seeded tiny knapsacks compare exact DP with exhaustive rational-valued subsets; twenty independent facility cases compare horizon-adjusted values against exhaustive subsets; twenty interacting portfolios check feasibility/value against exhaustive subset upper bounds without claiming heuristic optimality. Tests also cover free projects, strict cost types, reconstruction, DP caps, bounded improvement and rollback, all eight categories, energy accounting, shared materials, consumption reserves, budget exhaustion, simultaneous and ordered completions, population demand, storage overflow before deliveries, incomplete construction, duplicate suppression, event-invalidated reductions, exact conservation and result JSON round trips.

Local Python 3.14.3 measurements below use five solver-only runs per case, reporting median milliseconds, excluding valuation/simulation/serialization. Inputs are `Random(808+n)` with n items, integer costs `randrange(1,41)`, rational values `Fraction(randrange(1,101), randrange(1,5))`, and budget 400. DP processes n*401 cells; these are independent declared-value cases.

| Projects | Exact optimum | DP ms | Greedy, no trials: value / ms | Greedy, 96 trials: value / ms |
|---|---:|---:|---:|---:|
| 32 | 805.500 | 20.167 | 804.167 / 2.046 | 804.167 / 1.922 |
| 128 | 1783.167 | 86.135 | 1783.167 / 2.685 | 1783.167 / 3.532 |
| 512 | 3268.917 | 288.484 | 3268.917 / 12.954 | 3268.917 / 15.598 |

Timing variation explains the small reversed timings in the first row. The bounded neighborhood does not improve these samples. In the tested budget-ten counterexample `(cost,value) = (6,13),(5,10),(5,10)`, density plus best singleton returns 13; bounded replacement finds the exact optimum 20. These examples establish behavior and show the value/runtime tradeoff, not a general quality guarantee or large-scale budget compliance.

A seed-808 generated integration smoke run used 16 planets, 64 routes, eight missions, six ships, twelve events and 32 facility candidates. With a 180-minute simulation, 120-minute planning window, default infrastructure limits, and scheduling limits of 24 missions/eight units/300 expanded/900 generated states/two local trials, it completed 25 facilities, retained four construction credits, handled all twelve events and generated five transport requests. Simulation time was 12.438 seconds, with exact conservation, valid JSON round-trip output and zero rejected plans. The initial interacting portfolio used 96 local trials without improvement; later calls had no affordable eligible projects. Phase 9 has not started.
