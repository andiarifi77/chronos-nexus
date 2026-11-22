"""Lossless compact storage for immutable route rows in large simulator inputs."""
from array import array
from collections.abc import Mapping
import re
from struct import Struct

from .models import Route
from .validation import check


class PackedRoutes(Mapping):
    # IDs with a sequential numeric suffix are implicit; arbitrary IDs still work.
    row = Struct("<IIQQQddd??")

    def __init__(self):
        self.rows = bytearray()
        self.prefix = None
        self.dense = 0
        self.names = []
        self.index = {}
        self.nodes = []
        self.node_index = {}
        self.extra = {}
        self.paired = []
        self.unavailable = []
        self.by_origin = {}

    def __len__(self):
        return self.dense + len(self.names)

    def __iter__(self):
        for i in range(self.dense):
            yield self.prefix + str(i)
        yield from self.names

    def position(self, key):
        if self.prefix is not None and key.startswith(self.prefix):
            suffix = key[len(self.prefix):]
            if len(suffix) <= 12 and suffix.isascii() and suffix.isdecimal():
                number = int(suffix)
                if number < self.dense and str(number) == suffix:
                    return number
        return self.index[key]

    def __contains__(self, key):
        try:
            self.position(key)
            return True
        except KeyError:
            return False

    def node(self, key):
        index = self.node_index.get(key)
        if index is None:
            index = len(self.nodes)
            self.nodes.append(key)
            self.node_index[key] = index
        return index

    def _append_id(self, key, origin, destination):
        index = len(self)
        if index == 0:
            match = re.fullmatch(r"(.*?)(0)", key)
            if match:
                self.prefix = match[1]
        if not self.names and self.prefix is not None and key == self.prefix + str(index):
            self.dense += 1
        else:
            check(key not in self, "duplicate route ID")
            self.index[key] = index
            self.names.append(key)
        a, b = self.node(origin), self.node(destination)
        bucket = self.by_origin.get(a)
        if bucket is None:
            bucket = self.by_origin[a] = array("Q")
        bucket.append(index)
        return index, a, b

    def add_simple(self, key, origin, destination, distance, duration, fuel, risk, capacity,
                   reliability, available, wormhole):
        _, a, b = self._append_id(key, origin, destination)
        self.rows.extend(self.row.pack(a, b, duration, fuel, capacity, distance, risk,
                                       reliability, available, wormhole))
        if not available:
            self.unavailable.append(key)

    def add(self, edge):
        index, a, b = self._append_id(edge.id, edge.origin, edge.destination)
        if edge.reverse_id is not None:
            self.paired.append(edge.id)
        if not edge.available:
            self.unavailable.append(edge.id)
        # Rare distributions, paired edges and numbers not exactly representable
        # by the packed row keep the original validated record.
        if (edge.reverse_id is not None or edge.travel_distribution or
                max(edge.travel_time, edge.fuel, edge.capacity) >= 2**64 or
                int(edge.distance) != int(float(edge.distance))):
            self.extra[index] = edge
            self.rows.extend(bytes(self.row.size))
        else:
            self.rows.extend(self.row.pack(a, b, edge.travel_time, edge.fuel, edge.capacity,
                                           edge.distance, edge.risk, edge.reliability, edge.available, edge.wormhole))

    def __getitem__(self, key):
        index = self.position(key)
        if index in self.extra:
            return self.extra[index]
        a,b,time,fuel,capacity,distance,risk,reliability,available,wormhole = self.row.unpack_from(
            self.rows, index*self.row.size)
        return Route(key, self.nodes[a], self.nodes[b], distance, time, fuel, risk, capacity,
                     reliability, available, wormhole)

    def __setitem__(self, key, value):
        check(key == value.id, "route ID does not match mapping key")
        if key in self:
            previous = self[key]
            check((value.origin, value.destination) == (previous.origin, previous.destination),
                  "existing route endpoints cannot change")
            self.extra[self.position(key)] = value
        else:
            self.add(value)

    def outgoing(self, site):
        for index in self.by_origin.get(self.node_index.get(site), ()):
            key = self.prefix + str(index) if index < self.dense else self.names[index-self.dense]
            yield self[key]
