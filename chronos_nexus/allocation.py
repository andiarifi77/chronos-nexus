"""A bounded single-resource flow relaxation and conservative scheduler adapter.

Resources share one residual volume ledger in priority order. This heuristic is
not a multi-commodity optimum and does not turn flow into executable spacecraft.
"""

from collections import defaultdict, deque
from dataclasses import dataclass, replace
from fractions import Fraction as F
import heapq
from math import ceil

from .flow import FlowEdge, minimum_cost_flow
from .models import Mission
from .output import AllocationDemand, Plan
from .prediction import DeliveryPromise, predict
from .validation import check
from .search_budget import charge


@dataclass(frozen=True)
class AllocationPolicy:
    horizon: int = 10080
    reserve_minutes: int = 60
    max_nodes: int = 256
    max_edges: int = 2048
    max_demands: int = 32
    max_sources: int = 32
    max_requests: int = 64
    shortage_penalty: int = 1000
    waste_penalty: int = 1
    risk_weight: int = 10

    def __post_init__(self):
        for name in ("horizon", "max_nodes", "max_edges", "max_demands", "max_sources", "max_requests"):
            check(type(getattr(self, name)) is int and getattr(self, name) > 0, f"invalid {name}")
        for name in ("reserve_minutes", "shortage_penalty", "waste_penalty", "risk_weight"):
            check(type(getattr(self, name)) is int and getattr(self, name) >= 0, f"invalid {name}")


@dataclass(frozen=True)
class Shipment:
    origin: str
    destination: str
    resource: str
    amount: int
    route_ids: tuple[str, ...]


@dataclass(frozen=True)
class AllocationResult:
    shipments: tuple[Shipment, ...]
    relaxed: dict
    residual_volume: dict
    objective: F
    reduced: bool
    augmentations: int
    expanded: int
    candidate_nodes: int
    candidate_edges: int


def capacity_envelope(observation, end):
    """One conservative wave: subtract peak existing occupancy over the horizon."""
    marks = defaultdict(list)
    for r in observation.route_reservations:
        start, finish = max(observation.time, r.start), min(end, r.end)
        if start < finish:
            marks[r.edge].extend(((start, r.volume), (finish, -r.volume)))
    peaks = dict(observation.edge_occupancy)
    for edge, events in marks.items():
        used, peak = 0, peaks.get(edge, 0)
        for _, delta in sorted(events):
            used += delta
            peak = max(peak, used)
        peaks[edge] = peak
    return {e.id: max(0, e.capacity - peaks.get(e.id, 0)) for e in observation.routes}


def edge_cost(edge, policy):
    # Explicit proxy per cargo-volume unit; fuel/time are not actual per-ship costs.
    return (F(str(edge.distance)) + edge.fuel + edge.travel_time
            + policy.risk_weight * (F(str(edge.risk)) * edge.travel_time
                                    + 1 - F(str(edge.reliability))))


def allocate(observation, projections, policy=None, *, resource_order=(), excluded_sources=frozenset()):
    policy = AllocationPolicy() if policy is None else policy
    end = min(observation.time + policy.horizon, observation.horizon)
    residual = capacity_envelope(observation, end)
    routes = {e.id: e for e in observation.routes if e.available and e.reliability > 0}
    reverse = defaultdict(list)
    prices = {eid: edge_cost(e, policy) for eid, e in routes.items()}
    for e in routes.values():
        reverse[e.destination].append(e)
    grouped = defaultdict(list)
    for p in projections:
        grouped[p.resource].append(p)
    shipments, relaxed = [], {}
    objective, reduced, augmentations, expanded = F(0), False, 0, 0
    candidate_nodes, candidate_edges = 0, 0
    resources = sorted(observation.resources, key=lambda r: (not r.essential, -r.importance, r.id))
    rank = {r: i for i, r in enumerate(resource_order)}
    resources.sort(key=lambda r: rank.get(r.id, len(rank)))
    for resource in resources:
        rows = grouped[resource.id]
        needs = [p for p in rows if p.demand and p.available]
        targets = heapq.nsmallest(policy.max_demands, needs,
                                 key=lambda p: (p.exhaustion if p.exhaustion is not None else F(p.end), p.location))
        if not targets:
            continue
        # Reverse bounded shortest-distance exploration retains useful corridors.
        # It is a reduction heuristic, not a proof of infeasibility for omitted nodes.
        distances = {p.location: F(0) for p in targets}
        heap = [(F(0), v) for v in distances]
        heapq.heapify(heap)
        nodes = set()
        while heap and len(nodes) < policy.max_nodes:
            charge("allocation_nodes")
            d, v = heapq.heappop(heap)
            if v in nodes or distances[v] != d:
                continue
            nodes.add(v)
            candidate_nodes += 1
            for e in reverse[v]:
                candidate_edges += 1
                if residual[e.id] < resource.cargo_volume:
                    continue
                value = d + prices[e.id]
                if e.origin not in distances or value < distances[e.origin]:
                    distances[e.origin] = value
                    heapq.heappush(heap, (value, e.origin))
        candidates = [e for e in routes.values() if e.origin in nodes and e.destination in nodes
                      and residual[e.id] >= resource.cargo_volume]
        donors = sorted((p for p in rows if p.surplus and p.location in nodes
                         and (p.location, p.resource) not in excluded_sources),
                        key=lambda p: (-p.surplus, p.location))
        reduced |= bool(heap) or len(candidates) > policy.max_edges or len(needs) > len(targets) or len(donors) > policy.max_sources
        candidates = heapq.nsmallest(policy.max_edges, candidates, key=lambda e: (prices[e.id], e.id))
        donors = donors[:policy.max_sources]
        nodes.update(p.location for p in targets)
        index = {v: i + 4 for i, v in enumerate(sorted(nodes))}
        donor_nodes = {p.location: len(index) + 4 + i for i, p in enumerate(donors)}
        demand_nodes = {p.location: len(index) + 4 + len(donors) + i for i, p in enumerate(targets)}
        source, sink, dummy, retain = 0, 1, 2, 3
        edges = []
        def add(u, v, cap, cost=0):
            edges.append(FlowEdge(u, v, cap, cost))
            return len(edges) - 1
        total_supply = sum(p.surplus for p in donors)
        total_demand = sum(p.demand for p in targets)
        add(source, dummy, total_demand)
        add(dummy, retain, total_demand)
        add(retain, sink, total_supply)
        donor_arcs, demand_arcs, route_arcs = {}, {}, {}
        for p in donors:
            donor = donor_nodes[p.location]
            add(source, donor, p.surplus)
            add(donor, index[p.location], p.surplus)
            waste = min(p.surplus, int(p.waste))
            keep = add(donor, retain, p.surplus - waste)
            discard = add(donor, retain, waste, policy.waste_penalty)
            donor_arcs[p.location] = (p.surplus, keep, discard)
        for p in targets:
            receiver = demand_nodes[p.location]
            add(receiver, sink, p.demand)
            add(index[p.location], receiver, min(p.demand, p.receiving_capacity))
            penalty = F(policy.shortage_penalty) * F(str(resource.importance))
            demand_arcs[p.location] = add(dummy, receiver, p.demand, penalty)
        for e in candidates:
            route_arcs[e.id] = add(index[e.origin], index[e.destination],
                                  residual[e.id] // resource.cargo_volume,
                                  prices[e.id] * resource.cargo_volume)
        solution = minimum_cost_flow(len(index) + len(donors) + len(targets) + 4, edges,
                                     source, sink, total_supply + total_demand)
        check(solution.sent == total_supply + total_demand, "dummy shortage/retention network must be feasible")
        objective += solution.cost
        augmentations += solution.augmentations
        expanded += solution.expanded
        delivered = {p.location: p.demand - solution.flows[demand_arcs[p.location]] for p in targets}
        for v, q in delivered.items():
            relaxed[v, resource.id] = q
        flow = {eid: solution.flows[a] for eid, a in route_arcs.items()}
        adjacency = defaultdict(list)
        for e in candidates:
            adjacency[e.origin].append(e)
            residual[e.id] -= flow[e.id] * resource.cargo_volume
        # Decompose integral flow into donor-to-receiver requests. Cycles, if any,
        # are irrelevant to delivered quantities; their capacity remains debited.
        for origin, (supply, keep, discard) in donor_arcs.items():
            remaining = supply - solution.flows[keep] - solution.flows[discard]
            while remaining:
                queue, parents, target = deque([origin]), {origin: None}, None
                while queue:
                    v = queue.popleft()
                    if delivered.get(v, 0):
                        target = v
                        break
                    for e in adjacency[v]:
                        if flow[e.id] and e.destination not in parents:
                            parents[e.destination] = e
                            queue.append(e.destination)
                check(target is not None, "flow decomposition lost demand")
                path, v = [], target
                while v != origin:
                    e = parents[v]
                    path.append(e.id)
                    v = e.origin
                path.reverse()
                q = min(remaining, delivered[target], *(flow[eid] for eid in path)) if path else min(remaining, delivered[target])
                shipments.append(Shipment(origin, target, resource.id, q, tuple(path)))
                remaining -= q
                delivered[target] -= q
                for eid in path:
                    flow[eid] -= q
    return AllocationResult(tuple(shipments), relaxed, residual, objective, reduced, augmentations, expanded,
                            candidate_nodes, candidate_edges)


def _after_schedule(observation, proposal):
    """Hypothetical public state after the baseline's immediate commitments."""
    from .planning import validate_proposal
    withdrawals = defaultdict(int)
    missions = {m.id: m for m in observation.missions}
    promises = list(observation.delivery_promises)
    for a in proposal.plan.assignments:
        m = missions[a.mission_id]
        withdrawals[m.origin, m.cargo_type] += a.cargo_amount
        promises.append(DeliveryPromise(m.id, m.origin, m.destination, m.cargo_type,
                                        a.cargo_amount, a.departure, a.arrival, True))
    facilities = {f.id: f for f in observation.infrastructure}
    for c in proposal.plan.construction:
        f = facilities[c.infrastructure_id]
        for r, q in f.materials.items():
            withdrawals[f.location, r] += q
    ships = {s.id: s for s in observation.spacecraft}
    for r in proposal.refuels:
        withdrawals[ships[r.spacecraft_id].location, "fuel"] += r.amount
    locations = tuple(replace(v, resources={r: replace(i, stock=max(0, i.stock - withdrawals[v.id, r]))
                                           for r, i in v.resources.items()}) for v in observation.locations)
    exact = tuple((v, r, q - withdrawals[v, r]) for v, r, q in observation.physical_inventory)
    return replace(observation, locations=locations, physical_inventory=exact, delivery_promises=tuple(promises),
                   busy_ships=observation.busy_ships | {a.spacecraft_id for a in proposal.plan.assignments}
                              | {r.spacecraft_id for r in proposal.refuels},
                   assigned_missions=observation.assigned_missions | {a.mission_id for a in proposal.plan.assignments},
                   started_facilities=observation.started_facilities | {c.infrastructure_id for c in proposal.plan.construction},
                   route_reservations=(*observation.route_reservations,
                                       *validate_proposal(observation, proposal, observation.route_reservations)),
                   infrastructure=(),
                   building_facilities=(*observation.building_facilities,
                                        *((facilities[c.infrastructure_id], c.completion) for c in proposal.plan.construction)))


def plan_resources(planner, observation):
    from .planning import Proposal, validate_proposal
    policy = planner.allocation_policy or AllocationPolicy(horizon=observation.planning_horizon)
    horizon = min(policy.horizon, observation.planning_horizon)
    policy = replace(policy, horizon=horizon)
    # Original missions, construction and refueling are accounted for before any
    # proactive export, including requests retained from earlier planning calls.
    uncommitted = observation.generated_missions - observation.assigned_missions
    baseline = planner.schedule(replace(observation, missions=tuple(m for m in observation.missions
                                                                   if m.id not in uncommitted)))
    shadow = _after_schedule(observation, baseline)
    if uncommitted:
        safety = predict(replace(shadow, missions=tuple(m for m in shadow.missions if m.id not in uncommitted)),
                         horizon, reserve_minutes=policy.reserve_minutes)
        limits = {(p.location, p.resource): p.surplus for p in safety}
        receiving_limits = {(p.location, p.resource): min(p.demand, p.receiving_capacity) for p in safety}
        retry = planner.schedule(replace(shadow, missions=tuple(m for m in shadow.missions if m.id in uncommitted)),
                                 export_limits=limits, receiving_limits=receiving_limits)
        baseline = Proposal(replace(baseline.plan, assignments=baseline.plan.assignments + retry.plan.assignments),
                            baseline.refuels + retry.refuels)
        shadow = _after_schedule(observation, baseline)
    projections = predict(shadow, horizon, reserve_minutes=policy.reserve_minutes)
    allocation = allocate(shadow, projections, policy)
    by_key = {(p.location, p.resource): p for p in projections}
    resources = {r.id: r for r in observation.resources}
    ships = defaultdict(list)
    for s in shadow.spacecraft:
        if s.id not in shadow.busy_ships and s.id not in shadow.coordinated_members and s.availability_time <= shadow.time:
            volume = s.cargo_capacity - sum(resources[r].cargo_volume * q for r, q in s.cargo.items())
            if volume:
                ships[s.location].append(volume)
    requests, requested = [], defaultdict(int)
    identifiers = {m.id for m in observation.missions} | set(observation.assigned_missions)
    for item in allocation.shipments:
        # Requests may be unschedulable because this relaxation omits fuel, speed,
        # capabilities and temporal paths. Bound chunk count using ready ships.
        capacities = ships[item.origin]
        remaining = item.amount
        p = by_key[item.destination, item.resource]
        deadline = p.end if p.exhaustion is None or p.exhaustion <= observation.time else int(p.exhaustion)
        while remaining and capacities and len(requests) < policy.max_requests:
            volume = capacities.pop()
            amount = min(remaining, volume // resources[item.resource].cargo_volume)
            if not amount:
                continue
            serial = len(requests)
            mid = f"proactive:{observation.time}:{serial}:{item.origin}:{item.destination}:{item.resource}"
            while mid in identifiers:
                mid += ":next"
            identifiers.add(mid)
            requests.append(Mission(mid, item.origin, item.destination, item.resource, amount,
                                    deadline, 2 if resources[item.resource].essential else 1,
                                    resources[item.resource].importance, release_time=observation.time))
            requested[item.destination, item.resource] += amount
            remaining -= amount
    extra = (planner.schedule(replace(shadow, missions=tuple(requests))) if requests
             else Proposal(Plan(observation.version, observation.time)))
    scheduled = defaultdict(int)
    lookup = {m.id: m for m in requests}
    for a in extra.plan.assignments:
        m = lookup[a.mission_id]
        scheduled[m.destination, m.cargo_type] += a.cargo_amount
    demands = tuple(AllocationDemand(observation.time, p.end, p.location, p.resource, ceil(p.unmet),
                                    allocation.relaxed.get((p.location, p.resource), 0),
                                    requested[p.location, p.resource], scheduled[p.location, p.resource],
                                    ceil(p.unmet) - scheduled[p.location, p.resource],
                                    ceil(p.unmet) - p.demand) for p in projections if p.unmet)
    plan = replace(baseline.plan, assignments=baseline.plan.assignments + extra.plan.assignments,
                   predicted_shortages=tuple(p.shortage(observation.time) for p in projections if p.exhaustion is not None),
                   transport_requests=tuple(requests), allocation_demands=demands)
    result = Proposal(plan, baseline.refuels + extra.refuels)
    validate_proposal(observation, result, observation.route_reservations)
    stats = planner.allocation_statistics
    stats["calls"] += 1
    stats["augmentations"] += allocation.augmentations
    stats["flow_nodes_expanded"] += allocation.expanded
    stats["candidate_nodes"] += allocation.candidate_nodes
    stats["candidate_edges"] += allocation.candidate_edges
    stats["reduced_calls"] += allocation.reduced
    stats["requests"] += len(requests)
    planner.states += allocation.expanded
    planner.graph_nodes += allocation.expanded + allocation.candidate_nodes
    planner.candidates += len(allocation.shipments)
    return result
