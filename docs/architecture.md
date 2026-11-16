# Architecture and algorithm contracts

Architecture established in Phase 1. Models, IO/schema validation, the dynamic graph, and CLI are implemented in Phase 2. Other modules below remain planned; `output.py` provides structural result validation, not the operational plan validator.

| Module | Responsibility | Primary phase |
|---|---|---|
| io / models | Versioned schema, validation, IDs, serialization | 2 |
| graph | Compact adjacency, reverse adjacency, edge versions, mutable availability | 2 |
| datasets | Seeded generators, tiny oracles, private event streams | 3 |
| simulation | Clock, event heap, inventories, travel, construction, physical truth | 4 |
| validation / reservations | Independent plan checks, atomic reservations and rollback | 4 |
| metrics | Counters, accounting ledger, timing, score components | 4 |
| routing | Dijkstra, safe A*, Pareto labels and bounded variants | 5 |
| prediction / allocation | Shortage forecasts, single-resource flow relaxation, requests | 6 |
| scheduling | Ship assignment, repositioning, greedy construction, local improvement | 7 |
| infrastructure | Restricted knapsack DP and scalable heuristic | 8 |
| replanning | Dependencies, invalidation propagation, repair, opportunity refresh | 9 |
| hybrid | Original predictive candidate/repair/effort rules | 10 |
| controller / budget | Algorithm selection, uncertainty policy, stopping/fallback | 11 |
| benchmarks | Paired experiments, ablations, scaling, raw data and figures | 12 |

## Data flow and ownership

Input validation -> simulator-owned world -> observation snapshot -> forecasts -> tentative allocation requests -> routing/scheduling and construction candidates -> independent validation -> atomic plan commit -> execution -> metrics and new observation. A rejected candidate never changes physical stock. Planning reservations are versioned and either fully committed or rolled back. Allocation is not delivery; scheduled delivery is not successful receipt.

Only simulation can mutate physical state. Planner gets no reference to the private event queue or random outcome source. Test this with two worlds having identical observed prefixes and different unrevealed futures: deterministic planner decisions must match up to revelation.

Plans contain stable IDs, world version, decision dependencies, assignments, departure/arrival estimates, routes, fuel/refuel actions, cargo, resource and capacity reservations, construction starts, forecast episodes, and reasons for unmet demand. Plans and actual outcomes are separate outputs. Revalidation at departure and arrival handles changed conditions.

## Data structures and scaling

Use integer-indexed compact storage for large graph fields, adjacency edge IDs, and reverse adjacency. Avoid a dense V-by-V matrix and eagerly materialized all-pairs paths. Entity maps resolve external IDs. Event heap orders (time, event class, stable ID). Reverse indexes map edge/ship/location/resource IDs to decisions. Reservation intervals are stored only for used routes; measured workload determines whether sorted lists or interval trees are justified. Caches have capacity and version keys; graph changes cannot silently reuse stale paths. Snapshot views avoid copying the entire galaxy each planning call.

Incremental repair propagates through downstream ship assignments and resource promises, not just the directly broken edge. Unaffected feasible decisions can remain. Opportunity refresh is bounded and distinct from invalidation. Worst-case a global disruption affects the entire plan; incremental repair has no universal sublinear guarantee. Shortest-path state reuse is evaluated separately from decision dependency repair.

## Guarantees and analysis obligations

| Technique | Intended guarantee | Analysis parameters / verification |
|---|---|---|
| Dijkstra | Exact scalar nonnegative shortest path | V,E; binary-heap baseline O((V+E) log V), O(V+E) graph/search storage; exhaustive tiny paths |
| A* | Exact with suitable admissibility and reopening/consistency rules | Heuristic proof; zero heuristic agrees with Dijkstra; no assumed geometric bound with wormholes |
| Pareto labels | Nondominated set only if full compatible-state search completes | Number of labels L may grow exponentially; caps lose completeness; exhaustive tiny labels |
| Minimum-cost flow | Exact stated static single-commodity formulation if completed | V_f,E_f, augmentation count A; analyze chosen shortest-path implementation and numeric costs; compare tiny feasible flows |
| Greedy + local search | Feasibility, no global quality bound claimed | Missions M, ships S, candidate cap C, iterations I, route-query cost; compare tiny exact schedules |
| Knapsack DP | Exact independent integer-cost model | N projects, numeric budget B; O(NB) time; reconstruction space must be included; exhaustive subsets |
| Incremental repair | Valid repaired commitments after validation | Affected dependency subgraph plus routing/scheduling costs; include worst-case global propagation |
| Hybrid/controller | Best feasible incumbent under completed checks | Explicit caps and constituent costs; ablation, fixed-policy comparison, deadline tests |

These are design contracts, not final implementation complexity proofs. Each implemented major algorithm must supply best case, worst case, average case where a stated distribution makes it meaningful, space, pseudocode, correctness/limitations, and practical measurements. Count graph storage, heaps, labels, caches, reconstruction, and dependency indexes. Avoid unsupported average-case claims. No guaranteed approximation ratio without a proof.

## Original contribution and experimental method

Phase 10 proposes urgency from predicted shortage, candidate admission, dependency repair order, and budget allocation. The student reviews and contributes to the rules before implementation. Document ancestry and modifications; merely combining named algorithms does not establish originality or improvement.

Compare policies on the same input and observation rules, fixed budgets, and recorded seeds. Record feasible score and quality versus elapsed time, memory, convergence, and explored states. Include exact tiny references, full-replan baseline, prediction ablation, pruning ablation, hybrid-component ablations, and adaptive/fixed comparisons. Publish failures and infeasibility. Do not assume improvements in every metric. Pruning percentages require a comparable unpruned run; otherwise report unavailable. Extreme-scale execution is a target, not a proven capability.

## Source use

References previously identified: FreeOrion for conceptual decomposition, OR-Tools examples for model formulation, NetworkX as an optional small-instance verification oracle, SimPy for event-driven concepts, and Lifelong Planning A* for incremental-search concepts. No external code has been imported. Implementation phases must verify and cite the specific sources actually used, preserve attribution where applicable, and implement core algorithms directly.
