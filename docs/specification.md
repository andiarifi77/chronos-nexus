# Formal specification — Phase 1

## Authority and scope

The preserved professor brief is authoritative. Python and the 13-phase workflow are user requirements. All numerical defaults and mechanics below are **project assumptions (A)** because the brief leaves them unspecified; they are configurable and may be superseded by official evaluation rules. The two advanced challenges are included in scope. Examples of algorithms in the brief are alternatives, not a requirement to implement every named algorithm.

The system observes a changing galaxy and returns feasible resource, mission, route, and construction decisions under computational limits. Feasibility takes precedence over score; unmet needs are valid reported outcomes when no feasible service exists.

## A1 — Units, domains, and identities

Use integer simulation minutes and integer resource quantities in declared smallest units. Rates are rational quantities per minute; carry fractional production/consumption remainders between updates so event frequency cannot create resources. Distance uses declared distance units; speed is a positive multiplier relative to route reference speed. Currency uses integer credits. Coordinates are descriptive, not automatically valid travel bounds. Population is a nonnegative integer; technology and defense are nonnegative levels; importance, strategic value, and priority are nonnegative input values. Risk and reliability lie in [0,1]. Reject non-finite numbers and inconsistent references.

IDs are unique and stable within entity types. Routes form a directed multigraph, including parallel wormholes. Undirected links are two explicitly paired directed arcs with independent capacities by default. Distance/fuel may be zero, but realized traversal takes at least one minute. Counts in input must match records. Unsupported schema versions fail explicitly.

Resource records define unit cargo volume, importance, and whether essential. All seven example resource types are supported; resources are extensible. Quantities of different types are never added without declared conversion/normalization. Storage is per location and resource. Fuel in a tank is separate from cargo fuel and planetary stock.

## A2 — Time and event ordering

Default evaluation horizon: 30 days; planning horizon: 7 days, clipped at evaluation end. These are local defaults, not official values. Initial state is time zero. At each event time: (1) integrate the previous interval, including stock exhaustion; (2) apply external changes in stable event-ID order; (3) process arrivals and construction completions in stable ID order; (4) expire unfinished missions whose deadline is this time; (5) publish observations and replan once for the batch; (6) atomically validate and commit new departures/construction. Arrivals exactly at a deadline count as on time. External destruction at the same time as arrival takes precedence. Zero-time departure chains are disallowed by positive traversal duration.

Consumption, production, and population losses must be integrated piecewise at exhaustion and rate-change boundaries, not merely checked at the next unrelated event. Timed recovery is a simulator event and is unknown to the planner unless explicitly announced.

## A3 — Resources and population

For each location/resource over an interval, stock changes by production + accepted arrivals - actual consumption - outbound loading - refueling withdrawals - explicitly specified construction material use - discarded overflow. Stocks never become negative or exceed capacity. Unserved consumption becomes shortage, not negative stock. Overflow is waste. No implicit resource expiry. Reservations reduce available-to-promise stock without changing physical stock.

Global accounting includes planetary stocks, cargo, tanks, consumption, production, waste, destruction losses, and externally introduced/removed quantities. Fuel burned is consumption; tank transfers are internal transfers. Fuel cargo cannot also be counted as tank fuel.

Reported consumption rates are rates at the current population; after population changes they scale proportionally from declared per-person rates. Zero-population sites use explicit fixed facility consumption. Essential-resource shortages cause deaths using a configurable exposure rule: accumulate population × maximum essential unmet fraction × elapsed days × mortality coefficient; remove the integer part and carry the remainder. Default coefficient 0.01/day; default essential resources food and water. Integrate this rule consistently as population changes. Natural births are disabled; population additions come from explicit events or facility completion. Record every addition and death. This simplified rule is a project model, not a scientific claim.

## A4 — Travel, capacity, fuel, and fleets

For ship s on edge e, nominal duration = max(1, ceil(edge reference minutes / ship speed multiplier)). Edge fuel cost is fuel per ship traversal, independent of cargo in the initial model. Fuel is debited at entry; sufficient fuel and tank capacity are hard constraints. Refueling occurs only at a location exposing refueling capability, transfers available fuel stock into the tank, and takes a configurable duration (default one minute per operation). Initial sites explicitly declare capability.

Route capacity means simultaneous cargo-volume occupancy over [entry, exit); empty ships use one capacity unit to avoid unlimited zero-load passage. Each ship reserves max(1, loaded volume); opposing arcs do not share capacity unless a future official adapter specifies it. Actual occupancy governs entry. Delayed arrivals extend occupancy and invalidate conflicting future reservations; no future ship may enter merely because a nominal reservation ended. Storage capacity is rechecked at arrival; overflow is recorded as waste and does not count toward accepted mission delivery.

Blocks/collapse prevent new entries. Ships already traversing finish unless an explicit destruction event says otherwise. Mechanical failure while travelling pauses progress and retains occupancy until recovery; at a location it disables departures. Destruction removes the ship, records cargo/tank losses, releases reservations, and fails its in-progress mission. Risk changes affect subsequent entries; already sampled travel outcomes remain fixed.

Fleets are optional named ship groups. Default scheduling assigns individual ships. A coordinated fleet operation uses a common path and departure, slowest member speed, individual fuel checks, summed member capacity occupancy, and explicit cargo partitions. Membership cannot change during traversal. Fleet totals never hide an individual ship overload. Pirate blockades are hazard events, not a combat simulator.

## A5 — Missions and scheduling

Mission fields include origin, destination, resource type, amount, deadline, priority, importance, required capabilities, release time, and unique ID. Default mission is indivisible and served by one ship; multiple resource types use separate missions. Fleet operations may coordinate several such missions. Splitting and en-route preemption are disabled. Unstarted assignments may be replaced by higher priority work after reservations are released atomically. Repositioning and refueling consume time and resources even without delivery cargo.

Only accepted delivery at the specified destination by the inclusive deadline completes a mission. Late cargo may replenish stock but does not restore mission success. Statuses distinguish pending, scheduled, in progress, completed, failed, and cancelled. Cancellation is recorded and cannot erase scored demand. Horizon-end unfinished missions with later deadlines remain pending; due unfinished missions fail. Proactive requests reference a location/resource/forecast episode so repeated forecasts do not duplicate demand. Forecast reservations are adjusted after cancellation, failure, or revised supply.

## A6 — Infrastructure

Support energy plants, farms, hospitals, factories, defense systems, research stations, spaceports, and mining facilities as data-driven options. Each candidate specifies site, cost, duration, production/consumption deltas, population delta, energy delta, strategic value, and any technology/defense/refueling-capability effects. Energy deltas are stored in the energy resource vector exactly once. Candidates without an effect explicitly use zero; category names do not invent yields.

Budget is initial construction credits; deduct cost at start and prohibit overspending. No revenue replenishment, prerequisites, construction-slot limits, or recurring credit costs by default. Optional material requirements must be explicit and deducted from stock. Started construction is not cancelled by the planner. Effects begin at completion and persist; population effects are one-time additions, resource effects are rates. Initial model assumes independent additive effects; energy deficits are measured and penalized but do not silently switch off facilities. Any later coupling changes the optimization guarantee and must be documented.

## A7 — Uncertainty and information boundary

Routes provide reference/expected duration plus an optional discrete rational multiplier distribution with declared expectation one; absent distribution means deterministic duration. Multipliers and probabilities use exact numerator/denominator pairs, permitting both faster and slower travel. Sampling occurs at edge entry before speed rounding. Bounds and probabilities are validated. Reliability is the probability of avoiding destructive transit failure per traversal; ship reliability is an additional independent per-traversal survival probability. Path success under this assumption is the product of edge and ship factors. Risk is a separate exposure/severity preference, not another failure probability. Zero reliability makes a route ineligible for ordinary service.

Simulation owns future events, sampled outcomes, and random seeds. Planner input is a snapshot of observed state, revealed missions, known forecasts/distributions, and its own commitments. It never receives the future event queue or evaluation random generator. Known scheduled completions may be forecast; unexpected failures may not. Experiments use separate world-generation, exogenous-event, outcome, and planner random streams; policy-dependent traversals mean equal seeds alone do not imply identical outcomes. Document pairing limits.

## A8 — Mathematical formulation and algorithms

Let G_t=(V_t,E_t), resources r, ships s, missions m, and candidates j. Decisions include accepted deliveries q_m, assignments a_ms in {0,1}, paths p_m, departures d_m, and construction selections y_j in {0,1}. For indivisible missions q_m is either 0 or demand_m for successful completion. Maximize the score below subject to stock conservation, nonnegative/capacity-bounded inventory, ship capabilities and availability, route occupancy limits at every time, fuel bounds at every leg, precedence of travel/loading, deadlines for success, and sum(cost_j y_j) <= budget. Feasibility is checked against observed conditions at execution; an earlier feasible plan is not a promise against later disasters.

Weighted routing minimizes the sum of normalized distance, fuel, time, risk exposure, and -log(reliability) terms with nonnegative mission-specific weights. Normalization scales are fixed before a run, not recalculated per candidate. Pareto routing exposes tradeoffs that weighted sums alone can miss. Dominance comparisons require compatible location, time, fuel, and other feasibility state; a cheaper label is not automatically interchangeable with an earlier or better-fueled one.

For a single-resource static flow relaxation: minimize sum_e c_e x_e + sum_v penalty_v u_v, with 0 <= x_e <= capacity_e, unmet demand u_v >= 0, and flow balance including supplies and satisfied demand. Dummy shortage arcs make unmet demand explicit. Shared multi-resource capacity and discrete ship availability are not solved by independent flows; scheduling reconciles them and may return unsatisfied allocations.

Restricted construction solves max sum_j value_j y_j subject to integer credit budget, with independent fixed horizon-adjusted values. Dynamic programming is exact only under these assumptions and complete execution. It is pseudo-polynomial in numeric budget, not polynomial in its bit length. General scheduling contains routing/assignment problems such as TSP/VRP; budgeted selection contains 0/1 knapsack; fuel/time-constrained routing contains resource-constrained path problems. Thus exact integrated optimization is generally impractical. Ordinary nonnegative scalar shortest paths and the stated single-commodity flow model admit exact algorithms; Pareto label sets can be exponential. Bounded search is heuristic unless a bound is proved.

## A9 — Local scoring contract

This is a provisional project score, not the competition formula. Report raw components alongside normalized values. Fix positive normalization scales in scenario metadata before comparing policies. Let clip(x)=min(1,max(0,x)).

- S = 1 - deaths / population ever admitted (initial + revealed external additions + facility additions); S=1 for zero admitted population.
- U = 1 - weighted unmet consumption / weighted requested consumption, aggregated per-resource using fixed unit scales and importance; U=1 when demand is zero.
- E = clip(positive increase in economic-resource production capacity / fixed economic target), using declared economic resource weights.
- K = clip(positive total technology-level increase / fixed science target).
- X = fraction of colonies revealed during the run that receive their declared essential startup bundle; X=0 when none are revealed. Discovery alone earns no reward.
- H = priority-and-importance-weighted fraction of exogenous missions due by horizon completed on time; H=1 if none are due. Generated proactive missions are reported but do not inflate this denominator.

Q = 0.35S + 0.25U + 0.10E + 0.10K + 0.05X + 0.15H. Survival and resource security receive 60% because shortage prevention is central to the brief. Other weights keep development and service measurable; perform sensitivity experiments.

CivilizationScore = 100[Q - 0.05 clip(cost/C0) - 0.03 clip(waste/W0) - 0.05 F - 0.04 clip(risk/R0) - 0.03 clip(energy/J0)]. F is the weighted failed fraction of the same due exogenous mission cohort; waste and energy are normalized in declared units. Risk is sum(edge risk × occupied minutes × ship count), accumulated once per ship. Transport cost = ship operating credits/minute × actual travel/repair-in-transit time + fuel burned × fixed fuel credit price. Energy is actual energy resource consumption; fuel remains separately reported. All targets are required positive scenario metadata, not guessed hidden coefficients. Negative scores are permitted.

Local evaluation utility = CivilizationScore - 2 min(elapsed/budget_seconds,2) - 2 min(peak_memory/budget_bytes,2). Also report whether budgets were met; a penalty does not excuse a limit violation. This makes computational cost explicit while keeping raw civilization score comparable. Replacing weights/formulas for official evaluation must not change simulation accounting.

## A10 — Computational budget and fallback

Each invocation declares wall-time seconds, resident-memory bytes, and a simulation horizon. Local smoke profile: 10 seconds per planning call, 120 seconds whole run, 512 MiB resident process ceiling. These are development defaults, not required scale guarantees. Whole-run time includes load, planning, simulation, validation, and output; generator time is reported separately. Planning receives the remaining whole-run budget minus an output reserve (default 10%). Measure actual runtime and peak process memory, including applicable children; Python allocator-only metrics are supplemental.

Search checks deadlines, bounded candidate/label/cache counts, and memory headroom. A supervisor may enforce hard limits later; cooperative checks cannot guarantee exact hard cutoffs. Commit validated plans atomically and maintain a feasible fallback that cancels invalid unstarted work and performs no new action. In-progress physical commitments remain represented. If the input alone exceeds the budget, report an explicit unsupported/resource-limit outcome rather than claim a solution. A valid empty plan can still have shortages and a low score.

## Open official questions

Input/output wire format and streaming protocol; deadline/time precision; route-capacity interpretation; ship speed/fuel relation; reliability dependence and failure semantics; population survival rules; scoring coefficients and normalization; construction interactions; fleet obligations; permitted dependencies; exact hardware, time/memory accounting and limits; horizon and event revelation rules; treatment of impossible instances and partial outputs. No assumption above is presented as an official answer.
