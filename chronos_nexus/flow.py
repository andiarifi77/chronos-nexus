"""Integral minimum-cost flow, implemented with residual arcs and node potentials.

The public network has nonnegative rational costs and integer capacities. Reverse
arcs may have negative costs. No optimization/graph library is used.
"""

from dataclasses import dataclass
from fractions import Fraction
import heapq

from .validation import check
from .search_budget import charge


@dataclass(frozen=True)
class FlowEdge:
    origin: int
    destination: int
    capacity: int
    cost: Fraction | int


@dataclass(frozen=True)
class FlowResult:
    sent: int
    cost: Fraction
    flows: tuple[int, ...]
    augmentations: int
    expanded: int


def minimum_cost_flow(node_count, edges, source, sink, amount):
    """Return a minimum-cost maximum flow up to amount, with input-order flows.

    An undersupplied network returns sent < amount. Costs must be nonnegative
    int/Fraction values; callers express penalties using explicit dummy arcs.
    """
    check(type(node_count) is int and node_count > 0, "invalid flow node count")
    check(all(type(v) is int and 0 <= v < node_count for v in (source, sink))
          and source != sink, "invalid flow terminals")
    check(type(amount) is int and amount >= 0, "invalid requested flow")
    edges = tuple(edges)
    graph = [[] for _ in range(node_count)]
    references = []
    for e in edges:
        check(isinstance(e, FlowEdge), "expected FlowEdge")
        check(all(type(v) is int and 0 <= v < node_count for v in (e.origin, e.destination)),
              "invalid flow endpoint")
        check(type(e.capacity) is int and e.capacity >= 0, "invalid flow capacity")
        check(type(e.cost) in (int, Fraction) and e.cost >= 0, "flow cost must be nonnegative rational")
        # Nonnegative self loops cannot improve the objective.
        if e.origin == e.destination:
            references.append(None)
            continue
        a, b = len(graph[e.origin]), len(graph[e.destination])
        graph[e.origin].append([e.destination, b, e.capacity, Fraction(e.cost)])
        graph[e.destination].append([e.origin, a, 0, -Fraction(e.cost)])
        references.append((e.origin, a))
    potential = [Fraction(0)] * node_count
    sent, cost, augmentations, expanded = 0, Fraction(0), 0, 0
    while sent < amount:
        charge("flow_augmentations")
        distance, parent = [None] * node_count, [None] * node_count
        distance[source] = Fraction(0)
        heap = [(Fraction(0), source)]
        while heap:
            d, u = heapq.heappop(heap)
            if d != distance[u]:
                continue
            expanded += 1
            charge("flow_nodes")
            for index, (v, _, capacity, price) in enumerate(graph[u]):
                if not capacity:
                    continue
                candidate = d + price + potential[u] - potential[v]
                if distance[v] is None or candidate < distance[v]:
                    distance[v], parent[v] = candidate, (u, index)
                    heapq.heappush(heap, (candidate, v))
        if distance[sink] is None:
            break
        for v, d in enumerate(distance):
            if d is not None:
                potential[v] += d
        quantity, v = amount - sent, sink
        while v != source:
            u, index = parent[v]
            quantity = min(quantity, graph[u][index][2])
            v = u
        v = sink
        while v != source:
            u, index = parent[v]
            arc = graph[u][index]
            arc[2] -= quantity
            graph[v][arc[1]][2] += quantity
            cost += quantity * arc[3]
            v = u
        sent += quantity
        augmentations += 1
    flows = tuple(0 if ref is None else e.capacity - graph[ref[0]][ref[1]][2]
                  for e, ref in zip(edges, references))
    return FlowResult(sent, cost, flows, augmentations, expanded)
