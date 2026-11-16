"""Typed output envelope. Operational feasibility belongs to Phase 4."""

from dataclasses import dataclass, field
from typing import Literal

from .models import Count, ID, Nonnegative
from .validation import Model, check


@dataclass(frozen=True, slots=True)
class Assignment(Model):
    mission_id: ID
    spacecraft_id: ID
    departure: Count
    arrival: Count
    route_ids: tuple[ID, ...]
    cargo_type: ID
    cargo_amount: Count

    def _validate(self):
        check(self.arrival >= self.departure, "arrival precedes departure")


@dataclass(frozen=True, slots=True)
class Allocation(Model):
    origin: ID
    destination: ID
    resource: ID
    proposed: Count
    scheduled: Count
    unmet: Count

    def _validate(self):
        check(self.scheduled + self.unmet == self.proposed,
              "allocation must partition proposed into scheduled and unmet")


@dataclass(frozen=True, slots=True)
class MissionStatus(Model):
    mission_id: ID
    status: Literal["pending", "scheduled", "in_progress", "completed", "failed", "cancelled"]
    reason: str


@dataclass(frozen=True, slots=True)
class Construction(Model):
    infrastructure_id: ID
    start: Count
    completion: Count
    cost: Count

    def _validate(self):
        check(self.completion > self.start, "construction completion must follow start")


@dataclass(frozen=True, slots=True)
class Shortage(Model):
    location: ID
    resource: ID
    time: Count | None
    assumptions: str


@dataclass(frozen=True, slots=True)
class Replanning(Model):
    event_id: ID
    invalidated: tuple[ID, ...]
    retained: tuple[ID, ...]
    repaired: tuple[ID, ...]
    reason: str


METRIC_NAMES = frozenset({
    "civilization_score", "population_survival_rate", "resources_delivered",
    "resource_shortages", "resource_waste", "completed_missions", "failed_missions",
    "distance_travelled", "fuel_consumed", "transportation_cost", "total_risk",
    "graph_nodes_explored", "candidate_solutions_evaluated", "states_explored",
    "search_space_reduction_percent", "dynamic_events_handled", "average_replanning_seconds",
    "execution_seconds", "peak_memory_bytes",
})


@dataclass(frozen=True, slots=True)
class Metric(Model):
    value: float | dict[ID, Nonnegative] | None
    unit: ID
    reason: str = ""

    def _validate(self):
        check(self.value is not None or bool(self.reason.strip()), "null metric requires a reason")


@dataclass(frozen=True, slots=True)
class Plan(Model):
    world_version: Count
    generated_at: Count
    assignments: tuple[Assignment, ...] = ()
    allocations: tuple[Allocation, ...] = ()
    mission_schedule: tuple[MissionStatus, ...] = ()
    construction: tuple[Construction, ...] = ()
    predicted_shortages: tuple[Shortage, ...] = ()
    replanning: tuple[Replanning, ...] = ()

    def _validate(self):
        ids = [a.mission_id for a in self.assignments]
        check(len(ids) == len(set(ids)), "duplicate mission assignment")
        check(all(a.departure >= self.generated_at for a in self.assignments),
              "new assignment precedes plan generation")


@dataclass(frozen=True, slots=True)
class Result(Model):
    schema_version: Literal[1]
    status: Literal["planned", "completed", "resource_limit", "infeasible"]
    plan: Plan
    civilization_score: float | None
    statistics: dict[ID, Metric]

    def _validate(self):
        check(self.statistics.keys() == METRIC_NAMES, "statistics must contain exactly all 19 metrics")
        check(self.statistics["civilization_score"].value == self.civilization_score,
              "score disagrees with metric")
        vector_names = {"resources_delivered", "resource_shortages", "resource_waste"}
        counts = {"completed_missions", "failed_missions", "fuel_consumed", "graph_nodes_explored",
                  "candidate_solutions_evaluated", "states_explored", "dynamic_events_handled",
                  "peak_memory_bytes"}
        for name, metric in self.statistics.items():
            value = metric.value
            if value is None:
                continue
            check(isinstance(value, dict) == (name in vector_names), f"{name}: wrong metric shape")
            if name in vector_names:
                continue
            if name not in {"civilization_score", "search_space_reduction_percent"}:
                check(value >= 0, f"{name}: must be nonnegative")
            if name in counts:
                check(type(value) is int, f"{name}: requires integer count")
            if name == "population_survival_rate":
                check(value <= 1, "survival rate must be in [0,1]")
            if name == "search_space_reduction_percent":
                check(value <= 100, "search reduction cannot exceed 100 percent")
