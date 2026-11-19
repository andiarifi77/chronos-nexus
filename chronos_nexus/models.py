"""Version 1 domain models. Integer quantities and exact rational rates."""

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Annotated, Literal

from .validation import Model, check

ID = Annotated[str, "id"]
Count = Annotated[int, "nonnegative"]
PositiveInt = Annotated[int, "positive"]
Nonnegative = Annotated[float, "nonnegative"]
Positive = Annotated[float, "positive"]
Probability = Annotated[float, "probability"]
LocationKind = Literal["planet", "colony", "station", "other"]
FacilityKind = Literal["energy_plant", "farm", "hospital", "factory", "defense_system",
                       "research_station", "spaceport", "mining_facility"]
EventKind = Literal["wormhole_collapse", "route_unavailable", "pirate_blockade",
                    "spacecraft_destroyed", "emergency_medicine", "production_decrease",
                    "new_colony", "population_increase", "resource_unavailable",
                    "new_mission", "route_danger_increase", "mechanical_failure"]


@dataclass(frozen=True, slots=True)
class Rate(Model):
    numerator: int
    denominator: PositiveInt = 1

    @property
    def fraction(self):
        return Fraction(self.numerator, self.denominator)


@dataclass(frozen=True, slots=True)
class Resource(Model):
    id: ID
    unit: ID
    cargo_volume: PositiveInt
    importance: Nonnegative
    essential: bool = False


@dataclass(frozen=True, slots=True)
class Inventory(Model):
    stock: Count
    capacity: Count
    production: Rate
    consumption: Rate
    available: bool = True

    def _validate(self):
        check(self.stock <= self.capacity, "stock exceeds storage capacity")
        check(self.production.numerator >= 0 and self.consumption.numerator >= 0,
              "production and consumption rates must be nonnegative")


@dataclass(frozen=True, slots=True)
class Location(Model):
    id: ID
    kind: LocationKind
    coordinates: tuple[float, float, float]
    population: Count
    resources: dict[ID, Inventory]
    technology: Nonnegative
    defense: Nonnegative
    strategic_importance: Nonnegative
    refueling: bool = False
    startup_bundle: dict[ID, Count] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TravelOutcome(Model):
    multiplier: Rate
    probability: Rate

    def _validate(self):
        check(self.multiplier.numerator > 0, "travel multiplier must be positive")
        check(0 <= self.probability.fraction <= 1, "invalid outcome probability")


@dataclass(frozen=True, slots=True)
class Route(Model):
    id: ID
    origin: ID
    destination: ID
    distance: Nonnegative
    travel_time: PositiveInt
    fuel: Count
    risk: Probability
    capacity: PositiveInt
    reliability: Probability
    available: bool = True
    wormhole: bool = False
    reverse_id: ID | None = None
    travel_distribution: tuple[TravelOutcome, ...] = ()

    def _validate(self):
        if self.travel_distribution:
            check(sum(x.probability.fraction for x in self.travel_distribution) == 1,
                  "travel probabilities must sum exactly to one")
            check(sum(x.probability.fraction * x.multiplier.fraction
                      for x in self.travel_distribution) == 1,
                  "travel multiplier expectation must be one")


@dataclass(frozen=True, slots=True)
class Spacecraft(Model):
    id: ID
    location: ID
    cargo_capacity: Count
    fuel_capacity: Count
    speed: Positive
    current_fuel: Count
    availability_time: Count
    reliability: Probability
    operating_cost: Nonnegative
    capabilities: tuple[ID, ...] = ()
    cargo: dict[ID, Count] = field(default_factory=dict)

    def _validate(self):
        check(self.current_fuel <= self.fuel_capacity, "current fuel exceeds tank capacity")
        check(len(set(self.capabilities)) == len(self.capabilities), "duplicate capability")


@dataclass(frozen=True, slots=True)
class Fleet(Model):
    id: ID
    spacecraft_ids: tuple[ID, ...]
    coordinated: bool = False

    def _validate(self):
        check(bool(self.spacecraft_ids), "fleet must contain a spacecraft")
        check(len(set(self.spacecraft_ids)) == len(self.spacecraft_ids), "duplicate fleet member")


@dataclass(frozen=True, slots=True)
class Mission(Model):
    id: ID
    origin: ID
    destination: ID
    cargo_type: ID
    cargo_amount: PositiveInt
    deadline: Count
    priority: Nonnegative
    importance: Nonnegative
    required_capabilities: tuple[ID, ...] = ()
    release_time: Count = 0

    def _validate(self):
        check(self.deadline >= self.release_time, "deadline precedes release")


@dataclass(frozen=True, slots=True)
class Infrastructure(Model):
    id: ID
    location: ID
    kind: FacilityKind
    construction_cost: Count
    construction_time: PositiveInt
    production_delta: dict[ID, Rate]
    consumption_delta: dict[ID, Rate]
    population_impact: Count
    strategic_value: Nonnegative
    technology_delta: Nonnegative = 0
    defense_delta: Nonnegative = 0
    enables_refueling: bool = False
    materials: dict[ID, Count] = field(default_factory=dict)

    @property
    def energy_impact(self):
        """Net energy rate; canonical resource vectors prevent double counting."""
        return (self.production_delta.get("energy", Rate(0)).fraction -
                self.consumption_delta.get("energy", Rate(0)).fraction)


@dataclass(frozen=True, slots=True)
class Event(Model):
    id: ID
    time: Count
    kind: EventKind
    target: ID
    severity: Nonnegative
    resource: ID | None = None
    recovery_time: Count | None = None
    mission: Mission | None = None
    colony: Location | None = None
    routes: tuple[Route, ...] = ()
    population_delta: Count | None = None

    def _validate(self):
        if self.recovery_time is not None:
            check(self.recovery_time > self.time, "recovery must follow event")
        check((self.kind in ("new_mission", "emergency_medicine")) == (self.mission is not None),
              "mission payload required only for mission events")
        check((self.kind == "new_colony") == (self.colony is not None),
              "colony payload required only for new_colony")
        check((self.kind == "population_increase") == (self.population_delta is not None),
              "population_delta required only for population_increase")
        check((self.kind in ("production_decrease", "resource_unavailable")) ==
              (self.resource is not None), "resource required only for resource events")
        check(not self.routes or self.kind == "new_colony", "routes require new_colony")
        if self.kind in ("production_decrease", "route_danger_increase"):
            check(self.severity <= 1, "fractional severity must be in [0,1]")
        if self.kind == "new_colony":
            check(self.colony.kind == "colony" and self.colony.id == self.target,
                  "new colony target must match colony payload")
        if self.mission is not None:
            check(self.mission.id == self.target, "mission event target must match mission ID")
            check(self.mission.release_time >= self.time, "mission released before revelation")
            if self.kind == "emergency_medicine":
                check(self.mission.cargo_type == "medicine", "medical event must request medicine")


@dataclass(frozen=True, slots=True)
class Budget(Model):
    planning_seconds: Positive = 10
    run_seconds: Positive = 120
    memory_bytes: PositiveInt = 536870912
    output_reserve_fraction: Probability = 0.1

    def _validate(self):
        check(self.planning_seconds <= self.run_seconds, "planning budget exceeds run budget")
        check(self.output_reserve_fraction < 1, "output reserve must leave compute time")


@dataclass(frozen=True, slots=True)
class ScoreScales(Model):
    cost: Positive
    waste: Positive
    risk: Positive
    energy: Positive
    economy: Positive
    science: Positive
    resource_units: dict[ID, Positive]
    economic_weights: dict[ID, Nonnegative]
    fuel_credit_price: Nonnegative = 1


@dataclass(frozen=True, slots=True)
class Configuration(Model):
    score_scales: ScoreScales
    construction_budget: Count
    horizon: PositiveInt = 43200
    planning_horizon: PositiveInt = 10080
    budget: Budget = field(default_factory=Budget)
    mortality_per_day: Probability = 0.01
    refueling_minutes: PositiveInt = 1
    loading_minutes: PositiveInt = 1
