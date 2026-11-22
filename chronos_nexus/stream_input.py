"""Chunked version-1 scenario JSON reader, preserving strict schema checks."""

import json
import re
from typing import get_args, get_origin
from types import SimpleNamespace
from functools import lru_cache
from .models import Location, Inventory, Rate
from .packed_routes import PackedRoutes

from .io import _constant, _pairs
from .scenario import Scenario
from .validation import ValidationError, convert, hints


@lru_cache(maxsize=256)
def _resource_key(key):
    return key


@lru_cache(maxsize=32768)
def _inventory(stock, capacity, production, pd, consumption, cd, available):
    return Inventory(stock, capacity, Rate(production, pd), Rate(consumption, cd), available)


def inventory_row(raw, path):
    # Type-check before interning so True/1 and float/int never alias.
    if type(raw) is dict and raw.keys() == {"stock","capacity","production","consumption","available"}:
        prod, cons = raw["production"], raw["consumption"]
        if (type(prod) is dict and type(cons) is dict and
                prod.keys() == cons.keys() == {"numerator","denominator"}):
            numbers = (raw["stock"],raw["capacity"],prod["numerator"],prod["denominator"],
                       cons["numerator"],cons["denominator"])
            if all(type(v) is int for v in numbers) and type(raw["available"]) is bool:
                return _inventory(*numbers, raw["available"])
    return convert(raw, Inventory, path, decode=True)


# A full lexical match certifies the common normalized, deterministic route.
# Narrow numeric patterns guarantee finite exact integer conversion. Different
# key order, whitespace, escaped IDs, large numbers and extensions go through
# the ordinary JSON decoder and complete schema checks.
_ID = r'"([A-Za-z0-9_.:-]+)"'
_NAT = r'(0|[1-9][0-9]{0,8})'
_POS = r'([1-9][0-9]{0,8})'
_PROB = r'(0(?:\.[0-9]{1,16})?|1(?:\.0{1,16})?)'
_BOOL = r'(true|false)'
_SIMPLE_ROUTE = re.compile(
    r'\{"id":' + _ID + ',"origin":' + _ID + ',"destination":' + _ID
    + ',"distance":' + _NAT + ',"travel_time":' + _POS + ',"fuel":' + _NAT
    + ',"risk":' + _PROB + ',"capacity":' + _POS + ',"reliability":' + _PROB
    + ',"available":' + _BOOL + ',"wormhole":' + _BOOL
    + r',"reverse_id":null,"travel_distribution":\[\]\}'
)


class Reader:
    def __init__(self, stream, block_size):
        self.stream = stream
        self.size = block_size
        self.buffer = ""
        self.pos = 0
        self.eof = False
        self.decoder = json.JSONDecoder(object_pairs_hook=_pairs, parse_constant=_constant)

    def more(self):
        chunk = self.stream.read(self.size)
        self.buffer = self.buffer[self.pos:] + chunk
        self.pos = 0
        self.eof = not chunk

    def peek(self):
        while True:
            while self.pos < len(self.buffer):
                char = self.buffer[self.pos]
                if char not in " \t\n\r":
                    return char
                self.pos += 1
            if self.eof:
                return ""
            self.more()

    def take(self, delimiter):
        if self.peek() != delimiter:
            raise ValidationError(f"invalid JSON: expected {delimiter!r}")
        self.pos += 1

    def value(self):
        if not self.peek():
            raise ValidationError("invalid JSON: expected value")
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buffer, self.pos)
            except json.JSONDecodeError:
                if self.eof:
                    raise
            else:
                # A number at a chunk boundary may still have digits or an exponent.
                if (type(value) not in (float, int) or self.eof or
                        (end < len(self.buffer) and self.buffer[end] in " \t\n\r,}]")):
                    self.pos = end
                    return value
            self.more()

    def packed_routes(self, schema):
        routes = PackedRoutes()
        self.take("[")
        while self.peek() != "]":
            match = _SIMPLE_ROUTE.match(self.buffer, self.pos)
            if match:
                key, origin, dest, distance, time, fuel, risk, capacity, reliability, available, wormhole = match.groups()
                routes.add_simple(key, origin, dest, int(distance), int(time), int(fuel), float(risk),
                                  int(capacity), float(reliability), available == "true", wormhole == "true")
                self.pos = match.end()
            else:
                routes.add(convert(self.value(), schema, "routes", decode=True))
            if self.peek() == "]":
                break
            self.take(",")
            if self.peek() == "]":
                raise ValidationError("trailing comma in routes")
        self.take("]")
        return routes

    def array(self, annotation, path):
        self.take("[")
        if self.peek() != "]":
            while True:
                raw = self.value()
                if annotation is Location and type(raw) is dict and type(raw.get("resources")) is dict:
                    if all(type(k) is str and k.strip() for k in raw["resources"]):
                        inventories = {_resource_key(k): inventory_row(v, path) for k,v in raw["resources"].items()}
                        raw["resources"] = {}
                        location = convert(raw, annotation, path, decode=True)
                        location.resources.update(inventories)
                        yield location
                    else:
                        yield convert(raw, annotation, path, decode=True)
                else:
                    yield convert(raw, annotation, path, decode=True)
                if self.peek() == "]":
                    break
                self.take(",")
        self.take("]")


def read_scenario(stream, block_size=262144, *, compact=False):
    reader = Reader(stream, block_size)
    types = hints(Scenario)
    values = {}
    try:
        reader.take("{")
        if reader.peek() != "}":
            while True:
                key = reader.value()
                if not isinstance(key, str) or key not in types:
                    raise ValidationError(f"unknown scenario field: {key!r}")
                if key in values:
                    raise ValidationError(f"duplicate JSON key: {key}")
                reader.take(":")
                schema = types[key]
                if get_origin(schema) is tuple:
                    if key == "routes" and compact:
                        values[key] = reader.packed_routes(get_args(schema)[0])
                    else:
                        values[key] = tuple(reader.array(get_args(schema)[0], key))
                else:
                    values[key] = convert(reader.value(), schema, key, decode=True)
                if reader.peek() == "}":
                    break
                reader.take(",")
        reader.take("}")
        if reader.peek():
            raise ValidationError("invalid JSON: trailing data")
        missing = types.keys() - values.keys()
        if missing:
            raise ValidationError(f"missing scenario fields: {sorted(missing)}")
        if compact:
            result = SimpleNamespace(**values)
            Scenario.validate_references(result, result.events)
            return result
        obj = object.__new__(Scenario)
        for name, value in values.items():
            object.__setattr__(obj, name, value)
        obj._validate()
        return obj
    except ValidationError:
        raise
    except (ValueError, RecursionError) as exc:
        raise ValidationError(f"invalid JSON: {exc}") from exc
