"""Typed output envelope. Operational feasibility belongs to Phase 4."""

from dataclasses import dataclass, field
from typing import Literal

from .models import Count, ID, Nonnegative, Mission
from .validation import Model, check


@dataclass(frozen=True, slots=True)
class ScheduleStep(Model):
    kind: Literal["travel", "load", "refuel"]
    start: Count
    end: Count
    location: ID
    route_id: ID | None = None
    fuel: dict[ID, Count] = field(default_factory=dict)

    def _validate(self):
        check(self.end > self.start, "schedule steps must take positive time")
        check((self.kind == "travel") == (self.route_id is not None), "travel requires a route")
        check(not self.fuel or self.kind == "refuel", "fuel transfer requires refueling")


@dataclass(frozen=True, slots=True)
class ScheduledJob(Model):
    id: ID
    spacecraft_ids: tuple[ID, ...]
    cargo_assignments: dict[ID, ID]  # whole mission ID -> member spacecraft ID
    steps: tuple[ScheduleStep, ...]
    predecessors: tuple[ID, ...] = ()
    fleet_id: ID | None = None

    @property
    def start(self): return self.steps[0].start

    @property
    def end(self): return self.steps[-1].end

    def _validate(self):
        check(bool(self.spacecraft_ids) and len(set(self.spacecraft_ids)) == len(self.spacecraft_ids), "invalid job members")
        check(bool(self.cargo_assignments) and bool(self.steps), "empty scheduled job")
        check(len(set(self.predecessors)) == len(self.predecessors), "duplicate predecessor")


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
class InfrastructureDecision(Model):
    generated_at: Count
    horizon_end: Count
    algorithm: Literal["dp", "greedy", "hybrid"]
    exact: bool
    selected: tuple[ID, ...]
    cost: Count
    value: float
    reason: str
    candidates: Count
    omitted: Count = 0

    def _validate(self):
        check(self.exact == (self.algorithm == "dp"), "only independent DP decisions are exact")
        check(not self.exact or self.omitted == 0, "exact selection cannot omit candidates")
        check(self.omitted <= self.candidates and self.horizon_end >= self.generated_at, "invalid infrastructure report")


@dataclass(frozen=True, slots=True)
class RefuelingRecord(Model):
    spacecraft_id: ID
    location: ID
    start: Count
    completion: Count
    amount: Count

    def _validate(self):
        check(self.completion > self.start and self.amount > 0, "invalid refueling record")


@dataclass(frozen=True, slots=True)
class Shortage(Model):
    location: ID
    resource: ID
    time: Count | None
    assumptions: str
    generated_at: Count = 0


@dataclass(frozen=True, slots=True)
class AllocationDemand(Model):
    generated_at: Count
    horizon_end: Count
    location: ID
    resource: ID
    demand: Count
    relaxed: Count
    requested: Count
    scheduled: Count
    unmet: Count
    covered_by_promises: Count = 0

    def _validate(self):
        check(self.scheduled + self.unmet == self.demand, "unmet demand must include unscheduled quantities")
        check(self.scheduled <= self.requested <= self.relaxed <= self.demand,
              "allocation stages must be nonincreasing")
        check(self.covered_by_promises + self.relaxed <= self.demand,
              "new allocation duplicates existing promise coverage")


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
    refueling: tuple[RefuelingRecord, ...] = ()
    transport_requests: tuple[Mission, ...] = ()
    allocation_demands: tuple[AllocationDemand, ...] = ()
    jobs: tuple[ScheduledJob, ...] = ()
    cancel_jobs: tuple[ID, ...] = ()
    infrastructure_decisions: tuple[InfrastructureDecision, ...] = ()

    def _validate(self):
        ids = [a.mission_id for a in self.assignments]
        check(len(ids) == len(set(ids)), "duplicate mission assignment")
        check(all(a.departure >= self.generated_at for a in self.assignments),
              "new assignment precedes plan generation")


@dataclass(frozen=True, slots=True)
class HybridTrace(Model):
    time: Count
    call: Count
    operator: ID
    elapsed: Nonnegative
    score: float
    accepted: bool
    work: dict[ID, Count]


@dataclass(frozen=True, slots=True)
class ControlDecision(Model):
    time: Count
    algorithm: Literal["hold", "fast", "greedy", "hybrid"]
    reason: str
    allowance_seconds: Nonnegative
    size: Count
    urgency: Count
    uncertainty: Nonnegative
    memory_headroom: Nonnegative
    target_quality: float
    estimated_quality: float | None
    elapsed_seconds: Nonnegative
    work: dict[ID, Count]


@dataclass(frozen=True, slots=True)
class Result(Model):
    schema_version: Literal[1]
    status: Literal["planned", "completed", "resource_limit", "infeasible"]
    plan: Plan
    civilization_score: float | None
    statistics: dict[ID, Metric]
    score_components: dict[ID, float] = field(default_factory=dict)
    accounting: dict[ID, dict[ID, Nonnegative]] = field(default_factory=dict)
    diagnostics: tuple[str, ...] = ()
    routing_statistics: dict[ID, Count] = field(default_factory=dict)
    allocation_statistics: dict[ID, Count] = field(default_factory=dict)
    scheduling_statistics: dict[ID, Count] = field(default_factory=dict)
    infrastructure_statistics: dict[ID, Count] = field(default_factory=dict)
    replanning_statistics: dict[ID, Count] = field(default_factory=dict)
    hybrid_statistics: dict[ID, Count] = field(default_factory=dict)
    hybrid_trace: tuple[HybridTrace, ...] = ()
    uncertainty_statistics: dict[ID, Count] = field(default_factory=dict)
    control_statistics: dict[ID, Count] = field(default_factory=dict)
    control_trace: tuple[ControlDecision, ...] = ()
    runtime_statistics: dict[ID, Nonnegative] = field(default_factory=dict)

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
