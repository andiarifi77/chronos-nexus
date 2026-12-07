# Chronos Nexus

**Design and Analysis of Algorithms · Python 3.11+ · Version 0.4.0**

A colony needs food. Where should it come from, which ship can deliver it in time, and what happens if its route closes? Chronos Nexus makes these decisions using the information available at each simulation event. Its central design choice is to break one difficult optimization problem into smaller ones. Flow proposes a transfer, scheduling tests whether a ship can execute it, and a project-specific hybrid can revise both decisions when they conflict with construction.

**The strongest experimental result** came from a conflict over materials. A greedy planner spent the cargo on construction and scored **55.100**. The hybrid reconsidered that decision, served the mission and scored **74.995**. On a shared bottleneck the two approaches tied, and the hybrid took longer. [Algorithm comparisons](#what-the-experiments-show)

## Run a presentation demo

Open the project folder in PyCharm and run this in its **Terminal**. Python and the standard library are sufficient.

```sh
python -m chronos_nexus replay examples/orbital.json datasets/Chronos-Nexus.html --open
```

Press **Play** and select **Nyx** to see the energy forecast. Click the **00:28** diamond to pause when the direct Vega–Terra route closes. The event log shows why *Ice relay* switches to the yellow path through Selene. At **01:37**, Peregrine stops mid-flight and resumes at **01:49**.

The HTML file works offline. Inventories, decisions and scores update at event boundaries. Only ship motion is interpolated. **Run report** shows all 19 statistics for the entire recording, including reasons for unavailable values. Use `replay` for small examples and `simulate` for benchmarks because recording adds overhead. To show one delivery in detail, run the 60-minute example below.

```sh
python -m chronos_nexus route examples/minimal.json supply ship --algorithm astar
python -m chronos_nexus simulate examples/minimal.json presentation-result.json --scheduler adaptive --horizon 60 --outcome-seed 0
python -m chronos_nexus validate presentation-result.json --kind result
```

| What to show | What it explains |
|---|---|
| The route command returns arc `out`, 10 minutes and 25 units of fuel. | A* answers a path question for a ship ready to move. |
| In `presentation-result.json`, open `plan.jobs[0].steps`. Loading takes minutes 0–1 and travel takes minutes 1–11. | The scheduler turns the path into an executable sequence. Loading uses real time. |
| Under `statistics`, `completed_missions` is 1 and `resources_delivered` includes 50 food. | The simulator measures what actually arrived. The adjacent `.control.json` records time and memory. |

For a short presentation, follow the demo with the **25-day shortage calculation**, the **construction conflict**, and the **extreme-scale result**. Together they explain how the project predicts a need, improves a decision, and measures the price of limiting the search.

## Problem and model

At minute `t`, the galaxy is a directed weighted multigraph `Gₜ = (V, E)`. Vertices are planets, colonies and stations. Parallel routes and wormholes may differ in time, distance, fuel, risk, reliability, availability and capacity. The planner observes inventories, production, consumption, populations, spacecraft, fleets, released missions, construction and existing commitments. Future events, sampled travel times and unknown recovery times stay private.

The decisions are **who delivers what, by which path and time, and which facilities to start**. The objective combines survival, resource security, economic growth, science, colony development and on-time mission service. Routes, resources, ships and construction credits are shared. A locally attractive decision can spend something a more valuable mission needs. [Professor’s brief](docs/professor-requirements.txt) · [Input and output schema](docs/schema.md)

<details>
<summary>Mathematical formulation, score and operating assumptions</summary>

For mission `m` and ship `s`, let `a[m,s]` be a binary assignment, and choose a departure time and path. For facility `j`, let `y[j]` indicate a start. Over a finite horizon, the policy seeks the highest civilization score subject to these constraints.

```text
sum_s a[m,s] ≤ 1                         each mission is indivisible
sum_r volume[r] × cargo[s,r] ≤ capacity[s]
0 ≤ fuel[s] ≤ tank_capacity[s]           each traversal burns its stated fuel
sum of occupied ship volumes on e ≤ route_capacity[e] at every time
0 ≤ inventory[v,r] ≤ storage[v,r]
sum_j cost[j] × y[j] ≤ available construction credits
```

Ships must meet capability, availability, loading and predecessor constraints. On-time success requires the entire cargo to be accepted by the deadline. Coordinated fleet members follow a common route at the slowest member’s speed, with separate cargo holds, tanks and capabilities. A mission stays on one ship. Only unstarted work may be reassigned.

Time is measured in integer minutes, stock and rates are accounted for with exact rational arithmetic, and route occupancy uses half-open intervals. An empty ship occupies one capacity unit. The simulator integrates to an event time, reveals external changes, processes completions and releases, expires due work, then replans and starts eligible actions. Arrival at a deadline succeeds. A ship destroyed at that same instant is lost before arrival. Essential shortages reduce population using the largest unmet essential-demand fraction and the configured mortality rate.

The local score fixes unit scales before comparing policies. Let `clip(x) = min(1, max(0,x))`.

```text
Q = .35 survival + .25 resource_security + .10 economic_growth
    + .10 scientific_progress + .05 colony_expansion + .15 mission_success

Score = 100 × [Q − .05 clip(transport_cost / cost_target)
                 − .03 clip(weighted_waste / waste_target) − .05 mission_failure
                 − .04 clip(risk_exposure / risk_target) − .03 clip(energy_used / energy_target)]

Local utility = Score − 2 min(elapsed / time_limit, 2) − 2 min(memory / memory_limit, 2)
```

Survival is the fraction of all admitted people still alive. Security is one minus weighted unmet consumption divided by weighted requested consumption. Resource quantities are weighted by importance and divided by their resource unit scales. Economic and scientific growth are clipped positive changes in weighted production capacity and technology relative to fixed targets. Expansion credits a discovered colony after it receives its declared nonempty startup bundle. Mission success and failure use priority × importance over due, externally supplied missions. Generated relief deliveries still appear in operational counts. Empty population and demand receive full survival and security. An empty due mission cohort receives success one and failure zero. With no discoveries, expansion is zero.

Survival and security receive 60% of quality because protecting people and essential supplies is central to the problem. The bounded penalties keep unlike units comparable. Time and memory compliance are reported separately. The competition’s official score coefficients and hidden evaluation procedure have yet to be supplied. [Scoring implementation](chronos_nexus/simulation_metrics.py)

</details>

## How the algorithms fit together

| Decision | Technique | Guarantee |
|---|---|---|
| Which feasible path should a ship take? | Constrained Dijkstra, A* or Pareto label search | A completed, uncapped search is exact for its stated path objective and constraints. |
| Which shortages can be covered? | Inventory forecast and our minimum-cost flow solver | Exact for one resource on the selected static network. |
| Which ships can execute the transfers? | Greedy scheduling, bounded local improvement and independent replay | Accepted jobs satisfy the current observed constraints. |
| Which facilities should start? | Knapsack dynamic programming (DP) or greedy selection with local changes | Exact for independent projects with fixed benefits and a complete DP table. |
| What must change after a disruption? | Reverse dependency indexes and incremental repair | Invalid unstarted work and dependent holds can be released together. |
| Which improvement deserves the remaining time? | Predictive Budgeted Repair and an adaptive controller | The best feasible plan found so far (the incumbent) survives an interrupted search. |

### 1. Routing under fuel, time and risk constraints

Two paths to the same planet can leave a ship in different states. A cheap path may burn so much fuel that the final leg becomes impossible. The router therefore keeps several **labels** per location. Each records cost, elapsed time, fuel and reliability, with a predecessor for reconstructing the path. A mission’s weights combine normalized distance, fuel, time, risk exposure and reliability loss. Pareto search keeps routes for which improving one objective would worsen another.

Dijkstra expands the cheapest label so far. A* estimates the remaining cost by multiplying the fewest remaining hops, computed backwards, by the cheapest eligible edge. Every feasible suffix must pay at least that much. The bound remains safe for wormholes. A label can be discarded when another compatible label is no worse in every required dimension. With timed reservations, the comparison requires equal arrival times because a later slot can be the only available one. Explicit label caps can discard the only feasible path. [Router](chronos_nexus/routing.py) · [Routing tests](tests/test_routing.py)

### 2. Predicting shortages and allocating resources

**The professor’s example.** A planet has 10,000 food, produces 300 per day and consumes 700. It loses 400 per day, so it reaches zero in **25 days**. A confirmed delivery before then changes the forecast. An unscheduled request can suppress a duplicate request, but it cannot feed anyone. The forecast tracks physical stock, reserved departures and confirmed arrivals separately. Unknown arrival times receive no supply credit.

For one resource, the flow network connects protected donor surpluses to uncovered demand. Its objective is **transport and risk cost + shortage penalty + waste penalty**. A shortage arc gives the solver an explicit option when supply is insufficient. Each augmentation sends an integer quantity down the cheapest residual path. Reverse arcs allow an earlier transfer to be reassigned. Shortest-path potentials keep reduced costs nonnegative. These properties give a minimum-cost solution for the selected single-resource model.

Resources are processed in priority order. Each uses the remaining route volume after earlier allocations. Donors retain promised stock and a consumption reserve. The scheduler then tests the suggested transfers against actual ships and time slots. The output records how much was forecast, proposed, scheduled and left unmet. [Forecast](chronos_nexus/prediction.py) · [Allocation](chronos_nexus/allocation.py) · [Flow solver](chronos_nexus/flow.py)

### 3. Scheduling executable missions

The greedy scheduler orders missions by priority, importance, deadline and stable ID. For each, it considers eligible ships or complete fleets, plans repositioning, loading, refueling and travel, and checks cargo volume, shared stock, occupancy and deadlines. It then tries a bounded number of alternative orders. A high-priority long mission can crowd out two shorter missions whose combined value is greater.

An independent validator replays the whole proposed schedule against retained commitments. Changes occur in a detached copy. Cancelling a ship’s first unstarted assignment also releases downstream reservations that depended on it. The simulator commits the replacement atomically and checks physical constraints again when work starts. A separate exhaustive scheduler enumerates tiny static instances and supplies a reference optimum. [Scheduler](chronos_nexus/scheduling.py) · [Validator](chronos_nexus/schedule_validation.py) · [Exact reference](chronos_nexus/schedule_reference.py)

### 4. Choosing infrastructure

The eight categories are energy plants, farms, hospitals, factories, defense systems, research stations, spaceports and mining facilities. Construction spends credits and materials immediately. Population, resource rates, energy, refueling and strategic effects apply at completion. A project finishing early has more time to benefit the colony.

For independent projects with fixed values, integer costs and budget `B`, 0/1 knapsack compares **skip** against **build**. Processing budget cells in descending order lets each project enter once. Choice rows recover the selected projects. Costs are never rounded to make the recurrence fit. For interacting projects, the planner ranks candidates by benefit per credit, tries bounded changes and replays their joint effects. In a budget-ten example, density greedy picks a cost-six project worth 13. Two cost-five projects are worth 20 together. A replacement finds the better pair. [Knapsack](chronos_nexus/knapsack.py) · [Portfolio selection](chronos_nexus/infrastructure.py) · [Construction effects](chronos_nexus/construction.py)

### 5. Repairing decisions under uncertainty

When a route closes, a reverse index points to jobs that use it. The simulator follows predecessor links to downstream jobs, replays affected commitments, releases invalid holds and retains feasible work elsewhere. A reopened route or restored stock also creates an opportunity to reconsider lower-value work. An in-transit ship keeps its physical location and occupancy. Mechanical failure pauses it until an observed recovery. Destruction charges cargo and fuel losses to the ledger.

The **12 professor events** span route changes (wormhole collapse, closure, pirate blockade, increased danger), ship changes (destruction and mechanical failure), colony changes (60% production decrease, discovery, population increase, temporary resource unavailability) and requests (emergency medicine and a new high-priority mission). [Dependency index](chronos_nexus/dependencies.py) · [Repair implementation](chronos_nexus/replanning.py) · [Event tests](tests/test_replanning.py)

The simulator samples travel time, route failure and spacecraft failure from separate reproducible streams. The planner sees the declared probabilities. For the professor’s ten-hour route, a test uses eight hours with probability 5/7 and fifteen hours with probability 2/7, giving a mean of ten hours before speed rounding. A 4% failure chance means route survival 0.96. Risk exposure is accounted for separately. A reliability-aware scheduler combines traversal probabilities, estimates arrival distributions and can reject a mission with poor on-time prospects. [Uncertainty model](chronos_nexus/uncertainty.py)

## Predictive Budgeted Repair

Consider a research project that consumes the same materials as an urgent delivery. Selecting construction, then allocating stock, then routing ships can leave the mission infeasible. **Predictive Budgeted Repair (PBR)** lets a failed transport decision reopen the earlier decision that caused it. One trial can defer an unstarted project, restore its materials, rerun flow and schedule the delivery.

Shortest paths, minimum-cost flow, knapsack, greedy search and local search are established techniques implemented in this project. Our modification is the rule for **which targets enter, which coupled decisions to reopen, and where to spend the next trial**. [Hybrid implementation](chronos_nexus/hybrid.py)

1. **Rank urgency.** Estimate how much would be lost, how soon help could arrive, and how few ships could respond. With slack in minutes, use `urgency = loss × (1 + 1/max(1, alternatives)) / (1 + max(0, slack)/60)`. Slack is time to deadline or shortage minus optimistic response time. Mission loss is priority × importance. Relief loss uses the uncovered cargo value, doubled for essentials.
2. **Limit candidates and repair in order.** Prefer high urgency, then earlier deadline and stable ID. Admit up to 64 targets and 16 construction alternatives, subject to smaller configured limits. Safety repair of invalid work comes first. Rebuild selected dependent jobs in urgency order while enforcing their actual predecessor constraints.
3. **Try a coupled change.** Change the mission order or ship choice, exclude an unsuccessful donor or reprioritize a resource, or add, remove or swap a proposed facility. Recompute the downstream allocation and schedule on a copy.
4. **Allocate search time.** Try each affordable operator once. Four out of five subsequent trials favor the operator with the largest recent positive score gain per second, weighted by the urgency of unscheduled targets. Construction also receives weight for projects with time left to deliver benefits. The estimate uses the last four trials. Every fifth explores the least-tried operator. Stop at the shared budget or 24 joint trials.
5. **Keep a feasible answer.** Replay the proposal and evaluate the same public planning horizon. Retain only a validated improvement. The incumbent’s estimated score can rise within that call. Future events can still lower the realized score.

The **adaptive controller** chooses between holding its fallback, fast greedy, greedy and hybrid search. It considers problem size, urgent work, uncertainty, current commitments, distance from the target score and remaining time or memory. On worlds with at least 64 starting locations, the adaptive policy normally selects at most seven sites, 32 routes, four independent ships and eight projects. An explicit exact-DP request preserves its full candidate set. Regional search can miss faraway demand or a coordinated fleet. Outcomes and scoring still cover the whole galaxy. [Controller](chronos_nexus/control.py) · [Regional selection](chronos_nexus/region.py)

<details>
<summary>Algorithm pseudocode, correctness and complexity</summary>

```text
At each event time:
    advance stock, population and active operations to this time
    reveal events, settle completions, release missions and expire due work
    find affected decisions through reverse indexes and their dependent jobs
    retain feasible commitments and prepare a validated fallback
    select an algorithm and limits from the public state and remaining budget
    forecast shortages and known deliveries over the planning window
    choose candidate construction, allocate surplus, and schedule executable jobs
    while the chosen method has improvement trials and budget left:
        change a detached proposal and rebuild affected downstream decisions
        replay it independently and retain an improving feasible incumbent
    commit the validated proposal atomically and execute eligible starts
Publish a complete result or the last validated checkpoint with its observed time.
```

| Algorithm | Core step and correctness argument |
|---|---|
| Routing | Pop the lowest `g` or `g+h` label, extend feasible outgoing edges and prune compatible dominated labels. Nonnegative additive costs and the admissible hop bound justify exact scalar search when complete. |
| Min-cost flow | While required flow remains, run Dijkstra on reduced residual costs, update reachable potentials and augment by the path bottleneck. Integral capacities preserve conservation and integrality. Each shortest augmentation maintains minimum cost for its flow amount. |
| Independent knapsack | `DP[i,b] = max(DP[i−1,b], value[i] + DP[i−1,b−cost[i]])` when the item fits. Every feasible subset either omits or includes item i. By induction the recurrence covers the optimum. Positive free items are counted once. |
| Scheduling and repair | Release a cancelled unstarted chain and its dependent holds in a copy. Replay replacements against the retained jobs. A rejected trial leaves the incumbent intact. Changed physical conditions trigger another check. |
| Global accounting | For each resource, `initial + introduced + produced = final stock + cargo + tank fuel + consumed + construction materials + waste + destruction losses`. Internal transfers cancel. Burned fuel is consumption. The simulator checks this invariant using rational balances. |

The subproblem objectives differ. A route label sums weighted distance, fuel, duration, risk × duration and negative log survival, each normalized by a fixed scale. For flow, outgoing minus incoming at each node equals exports minus satisfied demand. Satisfied plus unmet equals demand. Each arc holds at most `floor(remaining_volume / volume_per_unit)` units. The default shortfall penalty is 1,000 × resource importance per unit. Retaining surplus exposed to overflow also incurs a penalty.

Construction values compare a portfolio with starting nothing new through the same horizon. The resource term weights ending stock minus ten times unmet consumption minus waste. Population, technology, defense and strategic benefits are weighted by the fraction of the horizon after completion. Refueling availability contributes once per site. When projects compete for materials or change one another’s rates, the planner evaluates them together.

**Why the joint problem is NP-hard.** With independent projects, costs and benefits, budgeted construction already contains 0/1 knapsack. For a scheduling reduction, consider one ship returning to a depot to load each mission. A sufficiently valuable final depot mission forces the last return. Scaling travel times above total loading overhead makes the horizon encode the knapsack budget and the mission rewards encode item values. Multiple constraints can leave exponentially many incomparable routing labels. These subproblems justify exact tiny references, provably safe dominance rules, and explicitly heuristic candidate and time limits.

In the table, `V,E` count sites and routes, `R` resource types, `M` missions and `K` forecast transfers or changes. Bounds count arithmetic operations. Exact rational values also incur costs depending on bit length.

| Major operation | Best or inexpensive case | Worst-case time | Space |
|---|---|---|---|
| Graph and simulation | An indexed route update takes expected O(1). | Build O(V+E) under expected hashing. Heap dispatch O(log H) per event for H queued entries. A fixed-population settlement with R types costs O(R log R), plus boundary integration when deaths change demand. | World state, event heap, live reservations and growing result history. Graph O(V+E) for bounded-size rows. |
| Constrained routing | Origin equals target gives constant search after validation. | O(V+E + X(L+A log A) + G log G + Z) for X extensions, G generated labels, L comparable labels, A reservations per edge and output path length Z. Pareto filtering can add O(G²). | O(V+E+reservations+G+Z). |
| Forecast | O(VR) with no transfers. | O(VR+M+K log K). Building the reduced network also scans candidate routes. | O(VR+M+K) before retained snapshots. |
| Single-resource flow | Zero requested flow needs only network construction. | O(N+A+U(N+A) log(N+A)) for N network nodes, A residual arcs, U augmentations. U is bounded by the requested integer flow. | O(N+A). |
| Greedy scheduling | Empty order needs a scan and validation. | Up to O((I+1)MU) mission/unit attempts for I order trials and U units, each paying for path search, fleet grouping and replay. Tiny exact enumeration grows exponentially with orders, ships and horizon. | Observation, reservations, cached path bounds and trial schedules. Exact reference additionally retains visited states. |
| Independent knapsack | O(n) when no items are selected. | O(n+nB′+n log n), where B′ is the smaller of budget and total eligible positive costs. Pseudo-polynomial in the numeric budget. | O(B′) values, O(nB′) reconstruction choices. |
| Interacting construction | One eligibility scan for an empty portfolio. | After individual valuation, O(C log C + (C+I)(C+T(C))) for C candidates, I local trials and joint replay cost T(C). | Bounded portfolio cache and a timed resource replay for the trial. |
| Incremental repair | An isolated change visits its incident references. | For D visited index links and Q affected jobs, closure and replay cost O(D + Q × replay cost), in addition to scans and ordering of pending work. Q can equal every pending job when all share a corridor. | O(indexed references + dependency links) plus detached replay state. |
| Timing uncertainty | No predecessor chain needs constant chain analysis after preparation. | O(kbd log(bd)+j log j) per analysis with k steps, b retained times, d outcomes and j ancestors. Excess timing states merge at the latest time in a bin, giving a pessimistic estimate. | O(jb+bd) plus capped caches. |
| PBR and controller | Feature scan and validated fallback when no refinement fits. | At most T+1 component pipelines and horizon evaluations after repair, with T≤24 for PBR. Each trial pays the costs above. | Component workspaces, a constant number of proposals, bounded traces and the world state. |

Expected constant-time dictionary access assumes ordinary hashing. A meaningful average for search needs a distribution over graph structure, slack, demand and disruptions. The experiments below give measured means, medians and ranges on named workloads. They cannot establish a distribution-free average or an approximation ratio.

</details>

## What the experiments show

**Does joint search earn its extra work?** The experiment ran each policy on the same scenario with three paired outcome seeds per case, identical public inputs within a case and the same outer budgets for the compared policies. The table reports mean final score in points. These component experiments predate the 0.3.1 scale runs in the next section. [Method results and repetitions](benchmarks/phase12/summary.json)

| Workload | Timed greedy seed | Greedy components | Nominal PBR | Interpretation |
|---|---:|---:|---:|---|
| Construction conflict | 55.100 | 55.100 | **74.995** | Deferring construction frees the mission’s cargo. |
| Predictable shortage | 58.333 | **74.821** | **74.821** | Proactive flow already solves it. Turning allocation off leaves 40 food units unmet. |
| Shared bottleneck | 72.283 | 72.283 | 72.283 | The hybrid spends more time for the same score. |
| Uncertain disruptions | 56.331 | 59.957 | **64.135** | The hybrid’s score varied across seeds, from 61.642 to 67.470. |
| All twelve events | 51.572 | **51.765** | 51.733 | Greedy slightly outscored nominal PBR on this case. |

![Measured score, runtime, explored states and within-call convergence](benchmarks/phase12/method-comparison.svg)

On the construction conflict, PBR improved its first-call estimated score from 55.000 to 55.100 to 74.995, reaching that last value after a median **35.15 ms**. It reported seven states and peak sampled memory of 59.17 MiB. Greedy reported four states and 58.36 MiB. In the twelve-event case, the reliability-aware adaptive and fixed-hybrid policies scored **51.768 and 51.790** respectively. Adaptive took **8.452 s** median versus **16.050 s** fixed and reported 94,569 versus 150,199 median states. This is the tradeoff the controller faces when it stops improving a feasible plan.

<details>
<summary>Exact references, ablations, pruning, replanning and profiling</summary>

| Question | Measured answer |
|---|---|
| Does exact search recover known answers? | Forty seeded small flow networks were checked against exhaustive integer flows. On three 12-item knapsacks, DP matched all 4,096 subsets at values 100, 105 and 91. On three tiny mission schedules, greedy earned 5, 6 and 7 against exact values 6, 7 and 8. Bounded improvement reached all three optima. [Tiny fixtures](examples/oracles.json) · [Component results](benchmarks/phase12/components.json) |
| What work does routing or flow actually do? | In a small routing comparison, Dijkstra and A* both found cost 2. A* used two forward expansions and ten reverse-bound nodes, versus ten forward expansions for Dijkstra. In a 66-node, 1,088-arc flow network, the solver sent 320 units at cost 960 in 64 augmentations (313.05 ms median across nine solver calls). [Routing tests](tests/test_routing.py) · [Flow tests](tests/test_allocation.py) |
| Which original PBR rule mattered? | In the earlier five-rule ablation study, disabling joint repair reduced the construction score from 74.995 to 55.100 and the unreachable-donor score from 70.823 to 52.083. Disabling urgency, candidate screening, urgency-based repair order or adaptive effort showed no consistent score loss across the main cases. [Ablations](benchmarks/phase10-results.json) · [Sensitivity](benchmarks/phase10-sensitivity.json) |
| Does incremental repair save work? | In twelve independent corridors with four local changes, full and incremental repair both completed twelve missions and scored 74.880. Validations fell from 48 to 4, and median command time fell from 9.845 s to 3.714 s. Reusing shortest-path bounds separately produced zero cache hits and took 4.522 s. [Repair runs](benchmarks/phase12/adversarial) |
| Is candidate pruning effective? | On the same 72-mission observation, screening cut candidate checks from 360 to 80. Both arms generated 25 path states and achieved value 12, so **state reduction was 0%**. Median worker time was 0.375 s with screening and 0.338 s without it. [Paired component measurements](benchmarks/phase12/components.json) |
| Which implementation changes improved performance? | Profiling found repeated schema validation and observation copying. On fixed medium input, median loading fell from 2.503 s to 1.445 s. Creating ten observations fell from 9.993 s to 3.779 s. Each comparison used three repetitions and the same work. [Profiles](benchmarks/phase12/profiles) · [Loading](benchmarks/phase12/loading.json) · [Snapshots](benchmarks/phase12/snapshots.json) |

The earlier raw runs include deadline failures, a checkpoint publication error and interrupted experiments. Incomplete horizons are excluded from final-score comparisons. The completed twelve-event nominal PBR runs took 16.388–17.505 s (median 16.863), with mean score 51.733 and sample standard deviation 0.033. The saved traces distinguish within-call convergence from final realized performance. [Archived attempts](benchmarks/phase12/archive) · [Exact-versus-heuristic graph](benchmarks/phase12/exact-comparison.svg)

</details>

### Submission scale follow-up

Version 0.3.1 was run on one generated galaxy per scale, with **360 simulated minutes**, a 120-minute forecast and 512 MiB. The 30-second series allowed 0.25 s per planning call. The 120-second series allowed 10 s. Each row is one attempt on a Windows 11 laptop with an AMD Ryzen 3 7320U, eight logical processors and 64-bit CPython 3.14.3. World, event, outcome and planner seeds were 1201, 2201, 3201 and 4201 respectively. Runs were sequential. Wall time includes CLI launch, raw input, execution and output. Peak memory is sampled process-tree resident memory. Data generation and independent validation are outside the timer. OS caches and background load were uncontrolled. [Hardware](benchmarks/scale-followup/hardware.json) · [Raw results and control records](benchmarks/scale-followup)

| Input | Planets / routes / initial missions | Budget | Verified minute | Wall time | Peak MiB | Missions completed / failed | Score |
|---|---|---:|---:|---:|---:|---:|---:|
| Small | 100 / 500 / 50 | 30 s | 360 | 3.51 s | 59.20 | 1 / 7 | 47.296 |
| Medium | 1,000 / 10,000 / 500 | 30 s | 360 | 8.27 s | 79.84 | 1 / 21 | 47.387 |
| Large | 10,000 / 100,000 / 5,000 | 30 s | 360 | 21.88 s | 148.67 | 1 / 122 | 47.345 |
| Extreme | 100,000 / 1,000,000 / 50,000 | 30 s | No checkpoint | 30.39 s | 290.48 | — | — |
| Small | 100 / 500 / 50 | 120 s | 360 | 2.56 s | 59.17 | 1 / 7 | 47.296 |
| Extreme | 100,000 / 1,000,000 / 50,000 | 120 s | 360 | **88.21 s** | **449.07** | **1 / 1,151** | **47.354** |

The extreme run delivered 82 units of energy, completed one facility and handled all 71 external events due in the horizon. The earlier implementation had exhausted memory during loading. The current adaptive path reads large input incrementally, packs common route records, and settles distant inventories before a relevant event or global check. Its planner considered six initial sites on each measured world. That allowed simulation of the whole galaxy within the default budget, at the cost of overlooking useful work elsewhere. One galaxy per scale gives no estimate of variation across hidden galaxies.

## Conclusions for the presentation

1. **Exactness belongs to a defined subproblem.** Flow can prove the cheapest way to allocate one resource on a static network. Only a timed ship schedule establishes that the proposed delivery can actually depart.
2. **Joint repair was most valuable when decisions competed for the same material.** The ablation reproduced the failure by switching that rule off. In cases already handled by greedy search, extra trials often bought little.
3. **Completing the simulation and serving the galaxy are different outcomes.** The million-route run met the 120-second budget, yet 1,151 missions failed. Broader geographic coverage under the same budget is the clearest remaining design problem.

## Technical reference

### Requirement coverage

| Number in the professor’s brief | Where to find it |
|---|---|
| 1–4 · Graph, entities, routes, multiple objectives | [Problem and model](#problem-and-model) and [routing](#1-routing-under-fuel-time-and-risk-constraints) |
| 5–7 and 11 · Allocation, scheduling, development, prediction | [Algorithm walkthrough](#how-the-algorithms-fit-together), including the 25-day forecast |
| 8–10 and 12 · Dynamic events, invalidation, selective repair, uncertainty | [Repair and uncertainty](#5-repairing-decisions-under-uncertainty) |
| 13–15 and 17 · Techniques, original contribution, analysis, search reduction | [Algorithm guarantees](#how-the-algorithms-fit-together), [PBR and complexity](#predictive-budgeted-repair), [measured comparisons](#what-the-experiments-show) |
| 16 and 18 · Increasing scales and computational budgets | [Scale evidence](#submission-scale-follow-up) and the budget controls below |

<details>
<summary>Data structures, outputs and the 19 required statistics</summary>

Stable-ID maps and directed adjacency lists index sites, ships and routes. A time-ordered heap handles events and completions. A rational stock ledger separates balances, reservations, cargo and losses. Interval reservations track shared route capacity. Reverse maps connect a decision to routes, ships, fleets, sites, inventory promises and other jobs. Paired residual arcs support flow reassignment. A DP value row and choice rows recover a construction portfolio. [Graph](chronos_nexus/graph.py) · [Accounting](chronos_nexus/accounting.py) · [Reservations](chronos_nexus/reservations.py)

Inputs specify galaxy topology, planets and inventories, resource types, spacecraft, missions, infrastructure and events. Generated bundles separate the public initial state from the simulator’s private event file. The result contains a civilization plan with spacecraft assignments, allocations, mission schedules, route selections, construction, predicted shortages and replanning decisions, plus score and statistics. Summing timestamped forecasts would count the same projected shortage repeatedly. [Output schema](chronos_nexus/output.py)

| Statistic / output key | Definition and unit |
|---|---|
| `civilization_score` | Local objective at the observed minute, in points. |
| `population_survival_rate` | Surviving fraction of all population admitted. |
| `resources_delivered` | Accepted destination cargo, in units by resource. |
| `resource_shortages` | Integrated unmet consumption, in units by resource. |
| `resource_waste` | Storage, production and delivery overflow, in units by resource. |
| `completed_missions` | Count of whole missions completed by deadline, including generated relief. |
| `failed_missions` | Count failed or expired by the observed minute, including relief. |
| `distance_travelled` | Actual distance in scenario distance units, including partial active legs. |
| `fuel_consumed` | Fuel units burned at edge entry. |
| `transportation_cost` | Operating credits for travel and repair pauses, plus fuel burned at the configured price. |
| `total_risk` | Sum of route risk × occupied spacecraft-minutes. |
| `graph_nodes_explored` | Routing, bound-preparation, allocation and flow node expansions, including revisits. |
| `candidate_solutions_evaluated` | Planner-reported candidate evaluations across components. |
| `states_explored` | Implementation counts of route labels, flow expansions and applicable DP cells. |
| `search_space_reduction_percent` | 100 × (1 − pruned states / unpruned states) for completed paired searches on the same observation and limits. Otherwise null with a reason. |
| `dynamic_events_handled` | Number of external events applied. Internal wakes and arrivals are separate. |
| `average_replanning_seconds` | Mean repair, planning and proposal-validation seconds per finished call. |
| `execution_seconds` | Raw result gives simulation seconds. The experiment reports inclusive command wall seconds. |
| `peak_memory_bytes` | Raw result gives worker peak resident bytes when available. The experiment reports peak sampled process-tree resident bytes. |

</details>

<details>
<summary>Budget controls, verification and reproduction commands</summary>

Default budgets are 120 s per run, 10 s per planning call and 512 MiB, with a 10% output reserve. CLI and scenario limits combine by minimum. Cooperative checks interrupt search between units of work and return a validated incumbent. In process mode an independent supervisor starts before input loading, monitors elapsed time and sampled resident memory, and can terminate the worker. Windows limits committed memory through a Job Object. POSIX limits the worker’s address space. Sampling can miss brief peaks, and scheduling, cleanup or blocking output can overshoot a wall deadline. The sidecar records actual compliance. If loading fails before a world can be validated, performance fields that require a world remain unavailable. [Supervisor](chronos_nexus/supervisor.py) · [OS controls](chronos_nexus/process_limits.py)

The published 0.3.1 wheel passed **316 tests** in a clean Windows CPython 3.14.3 environment and in the workspace. Eight installed-package jobs passed across Ubuntu and Windows with Python 3.11–3.14. Tests cover infeasible missions, reserve conservation, interrupted search, rollback, event sequences, extreme numeric inputs and independent exact references. [Installed test log](benchmarks/scale-followup/installed-tests.txt) · [Compatibility results](benchmarks/scale-followup/compatibility.json) · [Packages and hashes](benchmarks/scale-followup/installation.json)

From the repository root, use these commands to install the package and run the checks.

```sh
python -m pip install .
python -m unittest discover -v
python -m compileall -q chronos_nexus benchmarks tests
```

Run the current version directly from the checkout with `python -m chronos_nexus`, or use `chronos-nexus` after installation. The [archived 0.3.1 packages](benchmarks/scale-followup/artifacts) reproduce the scale study and predate the replay command. To install that historical build offline, use `python -m pip install --no-index --no-deps benchmarks/scale-followup/artifacts/chronos_nexus-0.3.1-py3-none-any.whl`.

To repeat the current six scale attempts, generate missing datasets with the original seeds. Each generator destination and the final results directory must be new. Existing matching input bundles can be reused. The harness checks the input hashes before each launch.

```sh
python -m chronos_nexus generate datasets/phase12/small --size small --seed 1201 --event-seed 2201
python -m chronos_nexus generate datasets/phase12/medium --size medium --seed 1201 --event-seed 2201
python -m chronos_nexus generate datasets/phase12/large --size large --seed 1201 --event-seed 2201
python -m chronos_nexus generate datasets/phase12/extreme --size extreme --seed 1201 --event-seed 2201
python -m benchmarks.scale_followup --output datasets/repeated-scale-audit
```

For historical comparisons, the [full experiment protocol](https://github.com/andiarifi77/chronos-nexus/blob/e9ac7e966d6aeb09e49a31f5864f1d15caadf0e2/README.md#reproduction) identifies the source snapshots, commands, repeated seeds, special repair budget and archived failures. [Benchmark harness](benchmarks/phase12.py) · [Hybrid experiments](benchmarks/phase10.py) · [Adaptive-control experiments](benchmarks/phase11.py)

</details>

### Sources

The team implemented the core algorithms in Python. The sources below informed the problem definition, algorithm analysis and platform-specific verification.

- Assignment objectives, outputs and evaluation criteria. [Original professor brief](docs/professor-requirements.txt)
- Shortest paths and residual-network optimization. [MIT 6.006 on Dijkstra](https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/d819e7f4568aced8d5b59e03db6c7b67_MIT6_006S20_lec13.pdf) · [MIT 6.854 on minimum-cost flow](https://ocw.mit.edu/courses/6-854j-advanced-algorithms-fall-2005/b0e838a7bc121b8afd86080ce4341f63_mincostflow.pdf)
- Numeric-budget dynamic programming and reductions. [MIT 6.006 on pseudo-polynomial algorithms](https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/mit6_006s20_lec18.pdf) · [MIT 6.006 on complexity](https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/fda666a4db1dc65b3d71be08115502bd_MIT6_006S20_lec19.pdf)
- Installation and process containment. [Python virtual environments](https://docs.python.org/3.14/library/venv.html) · [PyPA packaging guide](https://packaging.python.org/en/latest/tutorials/packaging-projects/) · [Microsoft Job Object limits](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)
