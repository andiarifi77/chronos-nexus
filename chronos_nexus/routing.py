"""From-scratch constrained Dijkstra/A* and exact/bounded Pareto label searches.

Fixed snapshot, nominal travel, no intermediate refueling or waiting actions.
Costs are additive nonnegative vectors. Exactness refers to these contracts,
not stochastic outcomes or the complete civilization optimization problem.
"""

from collections import defaultdict, deque
from dataclasses import dataclass, field
from fractions import Fraction as F
import heapq
from math import log, isfinite

from .models import (Count, ID, Nonnegative, Positive, PositiveInt, Probability,
                     Route, Spacecraft)
from .reservations import Reservation, Reservations, duration
from .validation import Model, check, ValidationError

OBJECTIVES = ("distance", "fuel", "time", "risk", "reliability")


@dataclass(frozen=True, slots=True)
class Weights(Model):
    distance: Nonnegative = 1
    fuel: Nonnegative = 1
    time: Nonnegative = 1
    risk: Nonnegative = 1
    reliability: Nonnegative = 1


@dataclass(frozen=True, slots=True)
class Scales(Model):
    distance: Positive = 100
    fuel: Positive = 100
    time: Positive = 60
    risk: Positive = 60
    reliability: Positive = 1


@dataclass(frozen=True, slots=True)
class RouteProfile(Model):
    weights: Weights = field(default_factory=Weights)
    scales: Scales = field(default_factory=Scales)


def mission_profile(mission):
    """Explicit baseline policy: urgent medicine values time/safety more than fuel."""
    if mission.cargo_type == "medicine":
        return RouteProfile(Weights(.1, .2, 5, 3, 5))
    return RouteProfile(Weights(1, 3, 1, 1, 2))


@dataclass(frozen=True, slots=True)
class RouteRequest(Model):
    origin: ID
    destination: ID
    ship: Spacecraft
    departure: Count
    deadline: Count
    cargo_volume: Count
    required_capabilities: tuple[ID, ...] = ()
    min_reliability: Probability = 0
    profile: RouteProfile = field(default_factory=RouteProfile)

    def _validate(self):
        check(self.deadline >= self.departure, "route deadline precedes departure")


@dataclass(frozen=True, slots=True)
class SearchLimits(Model):
    labels_per_node: PositiveInt = 32
    max_expansions: PositiveInt = 10000
    max_generated: PositiveInt = 50000


@dataclass
class SearchStats:
    expanded: int = 0
    generated: int = 0
    edge_checks: int = 0
    dominated: int = 0
    infeasible: int = 0
    truncated: int = 0
    heuristic_nodes: int = 0
    heuristic_edges: int = 0
    distinct_nodes: int = 0
    peak_queue: int = 0
    prepared_edges: int = 0


@dataclass(frozen=True, slots=True)
class RouteSolution:
    route_ids: tuple[str, ...]
    # distance, fuel, minutes, risk*minutes, -log(success probability)
    vector: tuple[F, ...]
    cost: F
    arrival: int
    success_probability: F

    @property
    def reliability(self):
        return float(self.success_probability)

    def as_dict(self):
        def number(value):
            try:
                result = float(value)
            except OverflowError as exc:
                raise ValidationError("route value exceeds numeric JSON output range") from exc
            check(isfinite(result), "route value exceeds numeric JSON output range")
            return result
        return {"route_ids": list(self.route_ids), "cost": number(self.cost), "arrival": self.arrival,
                "objectives": {name:number(x) for name,x in zip(OBJECTIVES,self.vector)},
                "success_probability": self.reliability}


@dataclass(frozen=True, slots=True)
class SearchResult:
    solutions: tuple[RouteSolution, ...]
    complete: bool
    reason: str
    stats: SearchStats

    @property
    def best(self):
        return min(self.solutions, key=lambda x:(x.cost,x.route_ids), default=None)


@dataclass(slots=True, eq=False)
class _Label:
    node: str
    vector: tuple[F, ...]
    cost: F
    parent: object = None
    edge: str | None = None
    active: bool = True


def edge_vector(edge, ship):
    minutes = duration(edge, ship)
    # Compute logs separately: multiplying tiny probabilities could underflow to zero.
    loss = F.from_float(-log(edge.reliability)) + F.from_float(-log(ship.reliability))
    return (F(str(edge.distance)), F(edge.fuel), F(minutes), F(str(edge.risk))*minutes, loss)


class RoutingGraph:
    """Immutable query snapshot; rebuild after changes to avoid stale-cache errors."""
    def __init__(self, nodes, routes):
        self.nodes = frozenset(nodes)
        self.routes = tuple(routes)
        ids = set()
        for edge in self.routes:
            check(isinstance(edge,Route), "expected Route record")
            edge.validate()
            check(edge.id not in ids, "duplicate route ID")
            check(edge.origin in self.nodes and edge.destination in self.nodes, "unknown route endpoint")
            ids.add(edge.id)

    @classmethod
    def from_dynamic(cls, graph):
        return cls(graph.node_ids(), graph.edges())

    def dijkstra(self, request, reservations=()):
        return self._search(request, reservations, pareto=False, heuristic="zero")

    def astar(self, request, reservations=(), *, heuristic="hops"):
        check(heuristic in ("hops","zero"), "only proved hops or zero heuristics are supported")
        return self._search(request, reservations, pareto=False, heuristic=heuristic)

    def pareto(self, request, reservations=()):
        return self._search(request, reservations, pareto=True, heuristic="zero")

    def bounded(self, request, reservations=(), *, limits=None):
        return self._search(request, reservations, pareto=True, heuristic="hops",
                            limits=SearchLimits() if limits is None else limits)

    def _search(self, request, reservations, *, pareto, heuristic, limits=None):
        request.validate()
        if limits: limits.validate()
        check(request.origin in self.nodes and request.destination in self.nodes, "unknown query endpoint")
        reservations = tuple(reservations)
        by_edge = defaultdict(list)
        for item in reservations:
            check(isinstance(item,Reservation) and type(item.start) is int and type(item.end) is int
                  and type(item.volume) is int and item.start >= 0 and item.end > item.start and item.volume > 0,
                  "invalid route reservation")
            by_edge[item.edge].append(item)
        ship, stats = request.ship, SearchStats()
        if (ship.location != request.origin or ship.availability_time > request.departure or
            request.cargo_volume > ship.cargo_capacity or (ship.reliability == 0 and request.origin != request.destination) or
            not set(request.required_capabilities) <= set(ship.capabilities)):
            return SearchResult((),True,"ship constraints infeasible",stats)
        if request.origin == request.destination:
            stats.generated = stats.expanded = stats.distinct_nodes = stats.peak_queue = 1
            return SearchResult((RouteSolution((),(F(0),)*5,F(0),request.departure,F(1)),),True,"complete",stats)
        factors = tuple(F(str(getattr(request.profile.weights,k))) / F(str(getattr(request.profile.scales,k)))
                        for k in OBJECTIVES)
        score = lambda vector: sum((v*w for v,w in zip(vector,factors)),F(0))
        adjacent, reverse = defaultdict(list), defaultdict(list)
        minimum = None
        for edge in self.routes:
            stats.prepared_edges += 1
            if not edge.available or edge.reliability == 0 or edge.capacity < max(1,request.cargo_volume):
                continue
            vector = edge_vector(edge,ship)
            cost = score(vector)
            adjacent[edge.origin].append((edge,vector,cost))
            reverse[edge.destination].append(edge.origin)
            minimum = cost if minimum is None else min(minimum,cost)
        hops = {}
        if heuristic == "hops":
            hops[request.destination] = 0
            queue = deque((request.destination,))
            while queue:
                node = queue.popleft()
                stats.heuristic_nodes += 1
                for parent in reverse[node]:
                    stats.heuristic_edges += 1
                    if parent not in hops:
                        hops[parent] = hops[node]+1
                        queue.append(parent)
            if request.origin not in hops:
                return SearchResult((),True,"unreachable in relaxed graph",stats)
        h = lambda node: hops.get(node,0) * (minimum or F(0)) if heuristic == "hops" else F(0)
        time_sensitive = bool(reservations)
        max_time = request.deadline-request.departure
        # Reliability bound comparisons use exact rational products (not rounded logarithms).
        probability_limit = F(str(request.min_reliability))
        successes = {}  # label -> exact independent success product
        root = _Label(request.origin,(F(0),)*5,F(0))
        successes[root] = F(1)
        labels = defaultdict(list, {root.node:[root]})
        heap = [(h(root.node),0,root)]
        serial, stats.generated, stats.peak_queue = 0,1,1
        seen, goals, interrupted = set(),[],False

        def dominates(a,b):
            # Reservation windows make different arrival times non-interchangeable.
            if time_sensitive and a.vector[2] != b.vector[2]: return False
            if pareto:
                return all(x<=y for x,y in zip(a.vector,b.vector)) and (
                    not probability_limit or successes[a] >= successes[b])
            return (a.cost <= b.cost and a.vector[1] <= b.vector[1] and a.vector[2] <= b.vector[2]
                    and (not probability_limit or successes[a] >= successes[b]))

        while heap:
            if limits and stats.expanded >= limits.max_expansions:
                interrupted=True
                break
            _,_,label = heapq.heappop(heap)
            if not label.active: continue
            stats.expanded += 1
            seen.add(label.node)
            if label.node == request.destination:
                if not pareto: break
                continue
            for edge,vector,cost in adjacent[label.node]:
                stats.edge_checks += 1
                if heuristic == "hops" and edge.destination not in hops:
                    stats.infeasible += 1
                    continue
                values = tuple(x+y for x,y in zip(label.vector,vector))
                probability = successes[label] * F(str(edge.reliability)) * F(str(ship.reliability))
                if values[1] > ship.current_fuel or values[2] > max_time or probability < probability_limit:
                    stats.infeasible += 1
                    continue
                start = request.departure + int(label.vector[2])
                extra = Reservation("query",edge.id,start,request.departure+int(values[2]),max(1,request.cargo_volume))
                if not Reservations.fits(by_edge[edge.id],extra,edge.capacity):
                    stats.infeasible += 1
                    continue
                if limits and stats.generated >= limits.max_generated:
                    interrupted=True
                    break
                child = _Label(edge.destination,values,label.cost+cost,label,edge.id)
                successes[child] = probability
                stats.generated += 1
                bucket = labels[child.node]
                if any(dominates(other,child) for other in bucket):
                    stats.dominated += 1
                    del successes[child]
                    continue
                survivors = []
                for other in bucket:
                    if dominates(child,other):
                        other.active=False
                        stats.dominated += 1
                    else: survivors.append(other)
                survivors.append(child)
                if limits and len(survivors) > limits.labels_per_node:
                    worst = max(survivors,key=lambda x:(x.cost,x.vector))
                    worst.active=False
                    survivors.remove(worst)
                    stats.truncated += 1
                labels[child.node] = survivors
                if child.node == request.destination:
                    # Retain discovered incumbents even if the queue budget stops before expansion.
                    goals.append(child)
                if child.active:
                    serial += 1
                    heapq.heappush(heap,(child.cost+h(child.node),serial,child))
                    stats.peak_queue = max(stats.peak_queue,len(heap))
            if interrupted: break
        stats.distinct_nodes = len(seen)
        # Target labels compare globally: their arrival times no longer affect suffix feasibility.
        frontier = []
        for goal in goals if pareto else ([min(goals,key=lambda x:x.cost)] if goals else []):
            if any(all(x<=y for x,y in zip(other.vector,goal.vector)) for other in frontier): continue
            frontier = [other for other in frontier if not all(x<=y for x,y in zip(goal.vector,other.vector))]
            frontier.append(goal)
        solutions = []
        for goal in frontier:
            path, pointer = [],goal
            while pointer.parent is not None:
                path.append(pointer.edge)
                pointer=pointer.parent
            solutions.append(RouteSolution(tuple(reversed(path)),goal.vector,goal.cost,
                                           request.departure+int(goal.vector[2]),successes[goal]))
        solutions.sort(key=lambda x:(x.cost,x.route_ids))
        if not pareto: solutions = solutions[:1]
        complete = not interrupted and stats.truncated == 0
        return SearchResult(tuple(solutions),complete,
                            "complete" if complete else "search limits discarded or left unexplored states",stats)
