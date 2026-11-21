"""Detached observations, interval reservations, and independent operational validation."""

from dataclasses import dataclass, replace
from math import ceil

from .models import Location, Mission, Resource, Route, Spacecraft, Infrastructure
from .output import Assignment, Construction, Plan
from .validation import check, ValidationError
from .reservations import Reservation, Reservations, duration


@dataclass(frozen=True, slots=True)
class Refuel:
    spacecraft_id: str
    amount: int


@dataclass(frozen=True, slots=True)
class Proposal:
    plan: Plan
    refuels: tuple[Refuel, ...] = ()


@dataclass(frozen=True, slots=True)
class Observation:
    time: int
    version: int
    locations: tuple[Location, ...]
    routes: tuple[Route, ...]
    resources: tuple[Resource, ...]
    spacecraft: tuple[Spacecraft, ...]
    missions: tuple[Mission, ...]
    infrastructure: tuple[Infrastructure, ...]
    busy_ships: frozenset[str]
    assigned_missions: frozenset[str]
    started_facilities: frozenset[str]
    construction_budget: int
    refueling_minutes: int
    coordinated_members: frozenset[str] = frozenset()
    commitments: tuple[Assignment, ...] = ()
    route_reservations: tuple = ()
    physical_inventory: tuple = ()
    delivery_promises: tuple = ()
    edge_occupancy: tuple = ()
    horizon: int = 43200
    planning_horizon: int = 10080
    generated_missions: frozenset[str] = frozenset()
    fleets: tuple = ()
    loading_minutes: int = 1
    pending_jobs: tuple = ()
    active_job_ids: frozenset[str] = frozenset()
    schedule_withdrawals: tuple = ()
    fixed_busy_ships: frozenset[str] = frozenset()
    scheduled_mission_ids: frozenset[str] = frozenset()
    building_facilities: tuple = ()  # (public facility definition, completion minute)
    consumption_basis: tuple = ()  # (site, resource, per-person rate, fixed adjustment)
    resource_scales: tuple = ()
    active_progress: tuple = ()  # (job, step index, in_step, loaded), no sampled duration
    unavailable_ships: frozenset[str] = frozenset()
    observed_changes: tuple = ()
    reconsider_jobs: frozenset[str] = frozenset()
    scoring: object = None  # detached revealed history/configuration for nominal evaluation
    # No event queue, outcome seed, RNG, sampled duration, or actual future arrival.


def validate_proposal(observation, proposal, reservations=()):
    """Pure preflight. Returns new route reservations; mutates neither world nor ledger.

    Ships must already be at mission origin. One assignment per ship; construction
    and refueling start now. Future departures conservatively ignore production.
    Execution rechecks physical constraints because future changes can invalidate promises.
    """
    check(isinstance(proposal, Proposal), "planner must return Proposal")
    check(not proposal.plan.jobs and not proposal.plan.cancel_jobs, "timed jobs require schedule validation")
    p = proposal.plan
    p.validate()
    check(not p.refueling, "Plan.refueling is execution history; request actions through Proposal.refuels")
    check(p.world_version == observation.version and p.generated_at == observation.time, "stale plan")
    sites = {v.id: v for v in observation.locations}
    ships = {s.id: s for s in observation.spacecraft}
    routes = {e.id: e for e in observation.routes}
    resources = {r.id: r for r in observation.resources}
    missions = {m.id: m for m in observation.missions}
    for m in p.transport_requests:
        check(m.id not in missions and m.id not in observation.assigned_missions, "duplicate transport request")
        check(m.release_time == observation.time and m.deadline <= observation.horizon,
              "invalid transport request window")
        check(m.origin in sites and m.destination in sites and m.cargo_type in resources,
              "unknown transport request endpoint/resource")
        check(all(m.cargo_type in sites[v].resources for v in (m.origin, m.destination)),
              "transport request lacks storage")
        missions[m.id] = m
    facilities = {f.id: f for f in observation.infrastructure}
    used = set(observation.busy_ships)
    stock = {(v.id, r): i.stock if i.available else 0 for v in sites.values() for r, i in v.resources.items()}
    new, all_reservations = [], list(reservations)

    def withdraw(site, resource, amount):
        key = (site, resource)
        check(key in stock and stock[key] >= amount, "insufficient available stock")
        stock[key] -= amount

    for a in p.assignments:
        check(a.spacecraft_id in ships and a.mission_id in missions, "unknown ship or mission")
        s, m = ships[a.spacecraft_id], missions[a.mission_id]
        check(s.id not in observation.coordinated_members, "coordinated fleet operations require Phase 7 scheduler")
        check(s.id not in used and m.id not in observation.assigned_missions, "ship or mission already assigned")
        used.add(s.id)
        check(a.departure >= max(observation.time, s.availability_time, m.release_time), "departure before availability")
        check(a.arrival <= m.deadline, "nominal arrival misses deadline")
        check(s.location == m.origin, "ship is not at mission origin")
        check(set(m.required_capabilities) <= set(s.capabilities), "ship lacks required capabilities")
        check(a.cargo_type == m.cargo_type and a.cargo_amount == m.cargo_amount, "incorrect mission cargo")
        volume = sum(resources[r].cargo_volume * q for r, q in s.cargo.items()) + resources[m.cargo_type].cargo_volume * m.cargo_amount
        check(volume <= s.cargo_capacity, "cargo capacity exceeded")
        volume = max(1, volume)
        inv = sites[m.origin].resources[m.cargo_type]
        reserve = m.cargo_amount + ceil(inv.consumption.fraction * (a.departure - observation.time))
        withdraw(m.origin, m.cargo_type, reserve)
        pos, time, fuel = m.origin, a.departure, s.current_fuel
        for edge_id in a.route_ids:
            check(edge_id in routes, "unknown route")
            edge = routes[edge_id]
            check(edge.origin == pos and edge.available and edge.reliability > 0, "disconnected or unavailable route")
            fuel -= edge.fuel
            check(fuel >= 0, "insufficient route fuel")
            end = time + duration(edge, s)
            reservation = Reservation(m.id, edge.id, time, end, volume)
            check(Reservations.fits(all_reservations, reservation, edge.capacity), "route capacity conflict")
            all_reservations.append(reservation)
            new.append(reservation)
            pos, time = edge.destination, end
        check(pos == m.destination and time == a.arrival, "route endpoint or arrival inconsistent")
        check(a.route_ids or m.origin == m.destination, "empty route for distinct endpoints")
    budget = observation.construction_budget
    seen_facilities = set(observation.started_facilities)
    completions = []
    for item in p.construction:
        check(item.infrastructure_id in facilities and item.infrastructure_id not in seen_facilities, "unknown or repeated construction")
        seen_facilities.add(item.infrastructure_id)
        f = facilities[item.infrastructure_id]
        check(item.start == observation.time and item.completion == item.start + f.construction_time
              and item.cost == f.construction_cost, "incorrect construction timing/cost")
        budget -= item.cost
        check(budget >= 0, "construction budget exceeded")
        for r, q in f.materials.items(): withdraw(f.location, r, q)
        completions.append((f, item.completion))
    if completions:
        from .construction import rate_timeline
        affected = {f.location for f, _ in completions}
        local = replace(observation, building_facilities=tuple((f,t) for f,t in observation.building_facilities
                                                               if f.location in affected))
        rate_timeline(local, completions, strict=True)
    for refuel in proposal.refuels:
        check(isinstance(refuel, Refuel) and type(refuel.amount) is int and refuel.amount > 0, "invalid refuel")
        check(refuel.spacecraft_id in ships, "unknown refuel ship")
        s = ships[refuel.spacecraft_id]
        check(s.id not in used and s.availability_time <= observation.time, "ship unavailable for refuel")
        used.add(s.id)
        check(sites[s.location].refueling and s.current_fuel + refuel.amount <= s.fuel_capacity, "invalid tank/refueling site")
        withdraw(s.location, "fuel", refuel.amount)
    # A shared ledger also protects demand through retained future withdrawals,
    # including known construction effects and all actions in this transaction.
    from .schedule_validation import StockBudget
    shared = StockBudget(replace(observation, building_facilities=(*observation.building_facilities, *completions)))
    for a in p.assignments:
        m = missions[a.mission_id]
        shared.take(m.origin, m.cargo_type, m.cargo_amount, a.departure)
    for f, _ in completions:
        for r, q in f.materials.items(): shared.take(f.location, r, q, observation.time)
    for refuel in proposal.refuels:
        shared.take(ships[refuel.spacecraft_id].location, "fuel", refuel.amount, observation.time)
    if completions:
        for v, r in tuple(shared.latest):
            if v in affected: shared.take(v, r, 0, observation.time)
    return new


class BaselinePlanner:
    """Priority-first scheduling with a selectable routing method; no scheduling optimization."""
    def __init__(self, routing="dijkstra", *, profiles=None, limits=None, allocation=False, allocation_policy=None,
                 infrastructure_policy=None):
        check(routing in ("direct","dijkstra","astar","pareto","bounded"), "unknown routing method")
        self.routing = routing
        self.profiles = {} if profiles is None else dict(profiles)
        self.limits = limits
        self.allocation = allocation
        self.allocation_policy = allocation_policy
        # Keep the historical baseline available for reproducible comparisons.
        self.infrastructure_policy = infrastructure_policy
        self.infrastructure_statistics = {k:0 for k in ("candidates", "states", "trials", "improvements",
                                                         "omitted", "dp_calls", "greedy_calls")}
        self.allocation_statistics = {"calls": 0, "augmentations": 0, "flow_nodes_expanded": 0,
                                      "candidate_nodes": 0, "candidate_edges": 0,
                                      "reduced_calls": 0, "requests": 0}
        self.candidates = 0
        self.states = 0
        self.graph_nodes = 0
        self.routing_stats = {name:0 for name in ("queries","expanded","generated","edge_checks",
                                                "dominated","infeasible","truncated","heuristic_nodes",
                                                "heuristic_edges","prepared_edges","incomplete_searches")}

    def __call__(self, observation):
        if self.allocation:
            from .allocation import plan_resources
            return plan_resources(self, observation)
        return self.schedule(observation)

    def schedule(self, observation, *, export_limits=None, receiving_limits=None):
        assignments = []
        tentative_reservations = []
        direct = {}
        for e in observation.routes:
            direct.setdefault((e.origin, e.destination), []).append(e)
        from .routing import RoutingGraph, RouteRequest, mission_profile
        router = RoutingGraph((v.id for v in observation.locations), observation.routes) if self.routing != "direct" else None
        resource_map = {r.id:r for r in observation.resources}
        supply = {(v.id,r):i.stock if i.available else 0 for v in observation.locations for r,i in v.resources.items()}
        for m in sorted(observation.missions, key=lambda m: (-m.priority, -m.importance, m.deadline, m.id)):
            if m.id in observation.assigned_missions:
                continue
            if supply.get((m.origin,m.cargo_type),0) < m.cargo_amount:
                continue
            if export_limits is not None and m.id in observation.generated_missions:
                if export_limits.get((m.origin, m.cargo_type), 0) < m.cargo_amount:
                    continue
                if receiving_limits.get((m.destination, m.cargo_type), 0) < m.cargo_amount:
                    continue
            accepted = False
            for ship in observation.spacecraft:
                if ship.location != m.origin or ship.id in observation.busy_ships or ship.id in observation.coordinated_members:
                    continue
                if ship.id in {a.spacecraft_id for a in assignments} or ship.availability_time > observation.time:
                    continue
                if not set(m.required_capabilities) <= set(ship.capabilities): continue
                if router is None:
                    choices = [((),observation.time)] if m.origin == m.destination else [
                        ((e.id,), observation.time+duration(e,ship)) for e in direct.get((m.origin,m.destination),())]
                else:
                    volume = sum(resource_map[r].cargo_volume*q for r,q in ship.cargo.items()) + resource_map[m.cargo_type].cargo_volume*m.cargo_amount
                    request = RouteRequest(m.origin,m.destination,ship,observation.time,m.deadline,volume,
                                           m.required_capabilities,profile=self.profiles.get(m.id,mission_profile(m)))
                    kwargs = {"limits":self.limits} if self.routing == "bounded" else {}
                    result = getattr(router,self.routing)(request,(*observation.route_reservations,*tentative_reservations),**kwargs)
                    self.routing_stats["queries"] += 1
                    self.routing_stats["incomplete_searches"] += not result.complete
                    for name in ("expanded","generated","edge_checks","dominated","infeasible","truncated","heuristic_nodes","heuristic_edges","prepared_edges"):
                        self.routing_stats[name] += getattr(result.stats,name)
                    self.graph_nodes += result.stats.expanded + result.stats.heuristic_nodes
                    self.states += result.stats.generated
                    choices = [(solution.route_ids,solution.arrival) for solution in result.solutions]
                for route_ids,arrival in choices:
                    self.candidates += 1
                    self.states += 1
                    a = Assignment(m.id, ship.id, observation.time,arrival,route_ids,m.cargo_type,m.cargo_amount)
                    candidate = Proposal(Plan(observation.version, observation.time, tuple(assignments + [a])))
                    try:
                        new_reservations = validate_proposal(observation, candidate, observation.route_reservations)
                    except ValidationError:
                        continue
                    assignments.append(a)
                    supply[m.origin,m.cargo_type] -= m.cargo_amount
                    if export_limits is not None:
                        key = (m.origin, m.cargo_type)
                        export_limits[key] = max(0, export_limits.get(key, 0) - m.cargo_amount)
                        key = (m.destination, m.cargo_type)
                        receiving_limits[key] = max(0, receiving_limits.get(key, 0) - m.cargo_amount)
                    tentative_reservations = new_reservations
                    accepted = True
                    break
                if accepted: break
        construction = []
        decisions = ()
        method = self.infrastructure_policy.method if self.infrastructure_policy else "id"
        if method in ("auto", "dp", "greedy") and observation.infrastructure:
            from .infrastructure import select_infrastructure
            from .allocation import _after_schedule
            base = Proposal(Plan(observation.version, observation.time, tuple(assignments)))
            shadow = replace(_after_schedule(observation, base), infrastructure=observation.infrastructure)
            chosen, decision, statistics = select_infrastructure(shadow, self.infrastructure_policy)
            construction = list(chosen)
            decisions = (decision,)
            for k,v in statistics.items(): self.infrastructure_statistics[k] += v
            self.candidates += statistics["candidates"]
            self.states += statistics["states"]
            validate_proposal(observation, Proposal(replace(base.plan, construction=chosen)), observation.route_reservations)
        for f in sorted(observation.infrastructure,key=lambda f:f.id) if method == "id" else ():
            if f.id in observation.started_facilities: continue
            item = Construction(f.id,observation.time,observation.time+f.construction_time,f.construction_cost)
            candidate = Proposal(Plan(observation.version,observation.time,tuple(assignments),
                                      construction=tuple(construction+[item])))
            self.candidates += 1
            self.states += 1
            try:
                validate_proposal(observation,candidate,observation.route_reservations)
            except ValidationError:
                continue
            construction.append(item)
        refuels = []
        assigned = {a.spacecraft_id for a in assignments}
        for s in observation.spacecraft:
            if s.id in assigned or s.id in observation.busy_ships or s.current_fuel == s.fuel_capacity:
                continue
            candidate = Proposal(Plan(observation.version, observation.time, tuple(assignments),construction=tuple(construction)),
                                 tuple(refuels + [Refuel(s.id, s.fuel_capacity - s.current_fuel)]))
            try:
                validate_proposal(observation, candidate, observation.route_reservations)
            except ValidationError:
                continue
            refuels.append(candidate.refuels[-1])
        return Proposal(Plan(observation.version, observation.time, tuple(assignments),construction=tuple(construction),
                             infrastructure_decisions=decisions), tuple(refuels))
