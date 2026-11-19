"""Sparse directed multigraph with compact numeric edge columns and stable IDs.

Unavailable edges remain indexed. No ID reuse or deletion/reindexing is performed.
Public records are immutable copies, never references to mutable numeric columns.
"""

from array import array
from dataclasses import replace

from .models import Route
from .scenario import validate_route_pairs
from .validation import ValidationError, check


class DynamicGraph:
    def __init__(self, nodes=(), routes=()):
        self._nodes = {}
        self._node_ids = []
        self._out = []
        self._in = []
        self._ids = []
        self._index = {}
        self._origin = array("Q")
        self._destination = array("Q")
        self._distance = array("d")
        self._risk = array("d")
        self._reliability = array("d")
        self._travel_time = array("Q")
        self._fuel = array("Q")
        self._capacity = array("Q")
        self._available = bytearray()
        self._wormhole = bytearray()
        self._edge_versions = array("Q")
        self._reverse = {}  # sparse: only paired edges
        self._distributions = {}  # sparse: deterministic edges need no extra record
        self.version = 0
        for node in nodes:
            self.add_node(node)
        self.add_routes(routes)

    @property
    def node_count(self):
        return len(self._nodes)

    @property
    def edge_count(self):
        return len(self._ids)

    def node_ids(self):
        """Read-only iteration of stable node identifiers, including isolated nodes."""
        return iter(self._node_ids)

    def add_node(self, node_id):
        check(type(node_id) is str and bool(node_id.strip()), "node ID must be nonblank string")
        check(node_id not in self._nodes, "duplicate node ID")
        self._nodes[node_id] = len(self._nodes)
        self._node_ids.append(node_id)
        self._out.append(array("Q"))
        self._in.append(array("Q"))
        self.version += 1

    def add_routes(self, routes):
        batch = tuple(routes)
        candidates = {}
        for route in batch:
            check(isinstance(route, Route), "expected Route")
            route.validate()
            check(route.id not in self._index and route.id not in candidates, "duplicate edge ID")
            check(route.origin in self._nodes and route.destination in self._nodes, "unknown endpoint")
            self._check_storage(route)
            candidates[route.id] = route
        # New pair members must be submitted in one batch; no half-pairs can escape.
        validate_route_pairs(candidates)
        for route in batch:
            i = len(self._ids)
            self._index[route.id] = i
            self._ids.append(route.id)
            self._origin.append(self._nodes[route.origin])
            self._destination.append(self._nodes[route.destination])
            for name in ("distance", "risk", "reliability", "travel_time", "fuel", "capacity", "available", "wormhole"):
                getattr(self, "_" + name).append(getattr(route, name))
            self._edge_versions.append(0)
            if route.reverse_id is not None:
                self._reverse[i] = route.reverse_id
            if route.travel_distribution:
                self._distributions[i] = route.travel_distribution
            self._out[self._origin[i]].append(i)
            self._in[self._destination[i]].append(i)
        if batch:
            self.version += 1

    @staticmethod
    def _check_storage(route):
        for name in ("travel_time", "fuel", "capacity"):
            check(getattr(route, name) < 2**64, f"{name}: exceeds unsigned 64-bit graph storage")

    def edge(self, edge_id):
        i = self._index[edge_id]
        return Route(id=edge_id, origin=self._node_ids[self._origin[i]],
                     destination=self._node_ids[self._destination[i]],
                     **{name: getattr(self, "_" + name)[i]
                        for name in ("distance", "risk", "reliability", "travel_time", "fuel", "capacity")},
                     available=bool(self._available[i]), wormhole=bool(self._wormhole[i]),
                     reverse_id=self._reverse.get(i), travel_distribution=self._distributions.get(i, ()))

    def edges(self):
        for edge_id in self._ids:
            yield self.edge(edge_id)

    def outgoing(self, node_id, *, available_only=False):
        return self._adjacent(self._out[self._nodes[node_id]], available_only)

    def incoming(self, node_id, *, available_only=False):
        return self._adjacent(self._in[self._nodes[node_id]], available_only)

    def _adjacent(self, indices, available_only):
        for i in indices:
            if not available_only or self._available[i]:
                yield self._ids[i]

    def edge_version(self, edge_id):
        return self._edge_versions[self._index[edge_id]]

    def update_edge(self, edge_id, **changes):
        mutable = {"distance", "risk", "reliability", "travel_time", "fuel", "capacity", "available", "travel_distribution"}
        check(not (changes.keys() - mutable), "IDs, endpoints, wormhole type and pairing are immutable")
        old = self.edge(edge_id)
        new = replace(old, **changes)  # validate before any mutation
        self._check_storage(new)
        if new == old:
            return
        i = self._index[edge_id]
        for name in changes.keys() - {"travel_distribution"}:
            getattr(self, "_" + name)[i] = getattr(new, name)
        if "travel_distribution" in changes:
            if new.travel_distribution:
                self._distributions[i] = new.travel_distribution
            else:
                self._distributions.pop(i, None)
        self._edge_versions[i] += 1
        self.version += 1

    def set_available(self, edge_id, available):
        self.update_edge(edge_id, available=available)

    def assert_consistent(self):
        """Explicit O(V+E) diagnostic, not run on every update."""
        seen_out, seen_in = set(), set()
        for node, indices in enumerate(self._out):
            for i in indices:
                check(self._origin[i] == node and i not in seen_out, "outgoing index corrupt")
                seen_out.add(i)
        for node, indices in enumerate(self._in):
            for i in indices:
                check(self._destination[i] == node and i not in seen_in, "incoming index corrupt")
                seen_in.add(i)
        check(seen_out == seen_in == set(range(self.edge_count)), "missing adjacency entry")
        validate_route_pairs({e.id: e for e in self.edges()})
