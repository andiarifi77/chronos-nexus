"""Cross-record validation for initial state and private event definitions."""

from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from .models import (Configuration, Count, Event, Fleet, Infrastructure, Location,
                     Mission, Resource, Route, Spacecraft)
from .validation import Model, check


def unique(records, name):
    result = {}
    for record in records:
        check(record.id not in result, f"duplicate {name} ID: {record.id}")
        result[record.id] = record
    return result


def validate_route_pairs(routes, additions=None):
    for route in routes.values() if additions is None else additions:
        if route.reverse_id is not None:
            reverse = routes.get(route.reverse_id)
            check(reverse is not None and reverse.id != route.id,
                  f"route {route.id}: missing distinct reverse arc")
            check(reverse.reverse_id == route.id and reverse.origin == route.destination
                  and reverse.destination == route.origin,
                  f"route {route.id}: reverse pair is not reciprocal")


@dataclass(frozen=True, slots=True)
class Scenario(Model):
    schema_version: Literal[1]
    planet_count: Count
    route_count: Count
    configuration: Configuration
    resources: tuple[Resource, ...]
    locations: tuple[Location, ...]
    routes: tuple[Route, ...]
    spacecraft: tuple[Spacecraft, ...]
    fleets: tuple[Fleet, ...]
    missions: tuple[Mission, ...]
    infrastructure: tuple[Infrastructure, ...]
    events: tuple[Event, ...]

    def _validate(self):
        self.validate_references(self.events)

    def validate_references(self, events):
        resources = unique(self.resources, "resource")
        locations = unique(self.locations, "location")
        from collections import ChainMap
        from .packed_routes import PackedRoutes
        compact = isinstance(self.routes, PackedRoutes)
        routes = self.routes if compact else unique(self.routes, "route")
        ships = unique(self.spacecraft, "spacecraft")
        missions = unique(self.missions, "mission")
        unique(self.fleets, "fleet")
        unique(self.infrastructure, "infrastructure")
        unique(events, "event")
        check(self.planet_count == sum(x.kind == "planet" for x in self.locations),
              "planet_count must equal initial planet records (colonies/stations excluded)")
        check(self.route_count == len(routes), "route_count does not match initial routes")

        def resource_map(mapping, label):
            check(not (mapping.keys() - resources.keys()), f"{label}: unknown resource")

        def location_valid(location):
            resource_map(location.resources, location.id)
            resource_map(location.startup_bundle, location.id)
            check(not (location.startup_bundle.keys() - location.resources.keys()),
                  f"{location.id}: startup bundle lacks storage")

        def route_valid(route):
            check(route.origin in locations and route.destination in locations,
                  f"{route.id}: unknown route endpoint")

        def mission_valid(mission):
            check(mission.origin in locations and mission.destination in locations,
                  f"{mission.id}: unknown mission endpoint")
            check(mission.cargo_type in resources, f"{mission.id}: unknown cargo type")
            check(all(mission.cargo_type in locations[v].resources
                      for v in (mission.origin, mission.destination)),
                  f"{mission.id}: cargo requires storage at both endpoints")

        for location in locations.values():
            location_valid(location)
        if compact:
            check(all(node in locations for node in routes.nodes), "unknown route endpoint")
            validate_route_pairs(routes, (routes[key] for key in routes.paired))
            routes = ChainMap({}, routes)  # Private discoveries cannot mutate public input.
        else:
            for route in routes.values():
                route_valid(route)
            validate_route_pairs(routes)
        for ship in ships.values():
            check(ship.location in locations, f"{ship.id}: unknown location")
            resource_map(ship.cargo, ship.id)
            check(sum(resources[r].cargo_volume * q for r, q in ship.cargo.items())
                  <= ship.cargo_capacity, f"{ship.id}: cargo exceeds volume capacity")
        memberships = set()
        for fleet in self.fleets:
            check(all(s in ships for s in fleet.spacecraft_ids), "unknown fleet member")
            check(not memberships.intersection(fleet.spacecraft_ids), "ship belongs to multiple fleets")
            memberships.update(fleet.spacecraft_ids)
            if fleet.coordinated:
                check(len({ships[s].location for s in fleet.spacecraft_ids}) == 1,
                      "coordinated fleet members must start together")
        for mission in missions.values():
            mission_valid(mission)
        for facility in self.infrastructure:
            check(facility.location in locations, "unknown infrastructure site")
            for mapping in (facility.production_delta, facility.consumption_delta, facility.materials):
                resource_map(mapping, facility.id)
                check(not (mapping.keys() - locations[facility.location].resources.keys()),
                      "infrastructure effects require existing storage entries")
            for r in set(facility.production_delta) | set(facility.consumption_delta):
                site = locations[facility.location]
                inv = site.resources[r]
                demand = inv.consumption.fraction
                if site.population:
                    demand *= Fraction(site.population + facility.population_impact, site.population)
                check(inv.production.fraction + facility.production_delta.get(r, ZERO).fraction >= 0
                      and demand + facility.consumption_delta.get(r, ZERO).fraction >= 0,
                      "individual infrastructure effect creates negative rate")
        scales = self.configuration.score_scales
        resource_map(scales.resource_units, "score scales")
        resource_map(scales.economic_weights, "economic weights")
        check(scales.resource_units.keys() == resources.keys(), "every resource needs a score unit scale")

        # Validate definitions chronologically, without exposing this private stream to a planner.
        for event in sorted(events, key=lambda e: (e.time, e.id)):
            if event.kind == "new_colony":
                check(event.target not in locations, "colony ID already exists")
                location_valid(event.colony)
                locations[event.target] = event.colony
                for route in event.routes:
                    check(route.id not in routes, "event route ID already exists")
                    route_valid(route)
                    routes[route.id] = route
                validate_route_pairs(routes, event.routes)
            elif event.mission is not None:
                check(event.target not in missions, "event mission ID already exists")
                mission_valid(event.mission)
                missions[event.target] = event.mission
            elif event.kind in ("wormhole_collapse", "route_unavailable", "pirate_blockade", "route_danger_increase"):
                check(event.target in routes, "event targets unknown route")
                if event.kind == "wormhole_collapse":
                    check(routes[event.target].wormhole, "collapse target is not a wormhole")
            elif event.kind in ("spacecraft_destroyed", "mechanical_failure"):
                check(event.target in ships, "event targets unknown spacecraft")
            else:
                check(event.target in locations, "event targets unknown location")
                if event.resource is not None:
                    check(event.resource in locations[event.target].resources,
                          "event resource has no inventory at target")


from .models import Rate
ZERO = Rate(0)
