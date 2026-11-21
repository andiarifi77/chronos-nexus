"""Predictive Budgeted Repair: explicit project-specific joint search rules.

Feasible whole-plan incumbents surround bounded allocation, transport and
construction neighborhoods. Established component algorithms retain their own
restricted guarantees; this integrated method has no optimality guarantee.
"""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
from fractions import Fraction as F
import heapq
from math import ceil
from time import perf_counter

from .allocation import AllocationPolicy, _after_schedule, allocate
from .horizon import evaluate
from .infrastructure import InfrastructurePolicy, Portfolio, select_infrastructure
from .models import Mission
from .output import AllocationDemand, Construction, InfrastructureDecision, Plan
from .planning import Proposal
from .prediction import predict
from .retained_validation import retain_equivalent, validate_retained_job
from .schedule_validation import released_observation, validate_schedule
from .scheduling import GreedyScheduler, SchedulingLimits
from .search_budget import SearchBudget, SearchStopped, charge
from .simulation_metrics import peak_memory_bytes
from .validation import ValidationError, check


@dataclass(frozen=True)
class HybridPolicy:
    trials: int = 24
    targets: int = 64
    facilities: int = 16
    essential_weight: int = 2
    smoothing_minutes: int = 60
    reserve_fraction: float = .1
    prediction: bool = True
    reduction: bool = True
    joint: bool = True
    repair_order: bool = True
    adaptive: bool = True
    trace_limit: int = 2048
    path_expanded: int = 20_000
    path_generated: int = 60_000
    bound_nodes: int = 50_000
    flow_nodes: int = 50_000
    flow_augmentations: int = 2000
    dp_cells: int = 200_000
    portfolio_evaluations: int = 4000
    forecast_segments: int = 200_000
    rollout_segments: int = 100_000
    screening: int = 200_000
    schedule_candidates: int = 10_000
    allocation_nodes: int = 50_000
    uncertainty_states: int = 100_000

    def __post_init__(self):
        for name in self.__dataclass_fields__:
            value = getattr(self, name)
            if name in ("prediction", "reduction", "joint", "repair_order", "adaptive"):
                check(type(value) is bool, f"invalid hybrid {name}")
            elif name == "reserve_fraction":
                check(type(value) in (int, float) and 0 < value < 1, "invalid validation reserve")
            else:
                check(type(value) is int and value >= (0 if name == "trials" else 1), f"invalid hybrid {name}")

    def work_limits(self):
        names = ("path_expanded", "path_generated", "bound_nodes", "flow_nodes", "flow_augmentations",
                 "dp_cells", "portfolio_evaluations", "forecast_segments", "rollout_segments",
                 "screening", "schedule_candidates", "allocation_nodes", "uncertainty_states")
        return {name: getattr(self, name) for name in names}


def urgency(loss, slack, alternatives, smoothing=60):
    """One-hour smoothing by default; scarcity is deliberately capped at two."""
    return F(loss) * (1 + F(1, max(1, alternatives))) / (1 + max(F(0), F(slack))/smoothing)


class Screen:
    """Optimistic fastest-ship travel bounds; no fuel, congestion or refill time.

    Sixteen destination tables at most. Passing a screen is not feasibility.
    Failed bounded searches elsewhere must never be used as impossibility proofs.
    """
    def __init__(self, o):
        self.o, self.tables = o, {}
        self.resources = {r.id: r for r in o.resources}
        self.reverse = defaultdict(list)
        speed = max((F(str(s.speed)) for s in o.spacecraft), default=F(1))
        for e in o.routes:
            charge("screening")
            if e.available and e.reliability > 0:
                self.reverse[e.destination].append((e.origin, max(1, ceil(F(e.travel_time)/speed))))

    def distances(self, destination):
        if destination in self.tables: return self.tables[destination]
        values, heap = {destination: 0}, [(0, destination)]
        while heap:
            d, v = heapq.heappop(heap)
            if values[v] != d: continue
            charge("screening")
            for u, duration in self.reverse[v]:
                if d+duration < values.get(u, float("inf")):
                    values[u] = d+duration
                    heapq.heappush(heap, (d+duration, u))
        if len(self.tables) >= 16: self.tables.pop(next(iter(self.tables)))
        self.tables[destination] = values
        return values

    def mission(self, m):
        origin, destination = self.distances(m.origin), self.distances(m.destination)
        best, count = float("inf"), 0
        volume = self.resources[m.cargo_type].cargo_volume*m.cargo_amount
        for s in self.o.spacecraft:
            charge("screening")
            if s.id in self.o.busy_ships or s.reliability <= 0: continue
            carried = sum(self.resources[r].cargo_volume*q for r,q in s.cargo.items())
            if volume+carried > s.cargo_capacity or not set(m.required_capabilities) <= set(s.capabilities): continue
            duration = (max(max(self.o.time, s.availability_time)+origin.get(s.location, float("inf")),
                            m.release_time)-self.o.time + self.o.loading_minutes
                        + destination.get(m.origin, float("inf")))
            best = min(best, duration)
            if self.o.time+duration <= min(m.deadline, self.o.horizon): count += 1
        return best, count


@dataclass(frozen=True)
class Choice:
    facilities: tuple = ()
    promote: tuple = ()
    excluded_assignments: frozenset = frozenset()
    excluded_sources: frozenset = frozenset()
    resource_order: tuple = ()
    risk_weight: int = 1


@dataclass
class Trial:
    proposal: object
    value: object
    choice: Choice
    order: tuple
    failed_sources: tuple
    pressure: dict
    need_resources: tuple


class Effort:
    """Warm each operator, exploit four times, explore on every fifth trial."""
    def __init__(self):
        self.history = {k: deque(maxlen=4) for k in ("transport", "allocation", "construction")}
        self.attempts = Counter()
        self.count = 0

    def choose(self, available, pressure, adaptive=True):
        names = [k for k in self.history if k in available]
        fresh = [k for k in names if not self.attempts[k]]
        if fresh: return fresh[0]
        if not adaptive or (self.count+1) % 5 == 0:
            return min(names, key=lambda k: (self.attempts[k], names.index(k)))
        def rate(k):
            rows = self.history[k]
            return pressure.get(k, 0)*sum(g for g,_ in rows)/max(1e-6, sum(t for _,t in rows))
        return max(names, key=lambda k: (rate(k), -self.attempts[k], -names.index(k)))

    def record(self, kind, gain, seconds):
        self.count += 1
        self.attempts[kind] += 1
        self.history[kind].append((max(0., gain), max(1e-6, seconds)))


class HybridScheduler(GreedyScheduler):
    def __init__(self, *, policy=None, clock=perf_counter, memory=peak_memory_bytes, **kwargs):
        super().__init__(**kwargs)
        self.policy = policy or HybridPolicy()
        self.clock, self.memory = clock, memory
        self.hybrid_statistics = Counter()
        self.hybrid_trace = []
        self._budget = None

    def evaluate(self, o, proposal, validated=None):
        if self.uncertainty_policy is not None:
            from .uncertainty import adjusted_evaluation
            return adjusted_evaluation(o,proposal,validated,policy=self.uncertainty_policy)
        return evaluate(o,proposal,validated)

    def _record(self, o, operator, value, accepted, started):
        row = dict(time=o.time, call=self.hybrid_statistics["calls"], operator=operator,
                   elapsed=max(0., self.clock()-started), score=value, accepted=accepted,
                   work=dict(self._budget.used))
        if len(self.hybrid_trace) < self.policy.trace_limit:
            self.hybrid_trace.append(row)
        else:
            self.hybrid_statistics["trace_omitted"] += 1

    def _fallback(self, o):
        # Phase 9 has already repaired invalid observed dependencies in simulation.
        # Also handle flagged invalid promises for direct callers of this API.
        removed = set()
        for job in sorted(o.pending_jobs, key=lambda j: (j.start, j.id)):
            if job.id not in o.reconsider_jobs or job.id in removed: continue
            try: validate_retained_job(o, job.id)
            except ValidationError:
                _, closure = released_observation(o, (job.id,))
                removed.update(closure)
        proposal = Proposal(Plan(o.version, o.time, cancel_jobs=tuple(sorted(removed))))
        validate_schedule(o, proposal)
        return proposal

    def _facilities(self, o):
        if self.infrastructure_policy.method == "off": return (), ()
        end = min(o.horizon, o.time+o.planning_horizon)
        candidates = tuple(f for f in o.infrastructure if f.id not in o.started_facilities
                           and o.time+f.construction_time <= end and f.construction_cost <= o.construction_budget)
        portfolio = Portfolio(o, candidates)
        ranked = []
        for f in candidates:
            value = portfolio.evaluate((f.id,))
            ranked.append((-(value or F(0))/max(1, f.construction_cost), f.id, f))
        ranked.sort(key=lambda x: x[:2])
        keep = len(ranked) if not self.policy.reduction else self.policy.facilities
        pool = tuple(row[2] for row in ranked[:keep])
        self.hybrid_statistics["facility_omissions"] += max(0, len(ranked)-keep)
        ip = self.infrastructure_policy
        if ip.method == "id":
            ids, budget = [], o.construction_budget
            for f in sorted(pool, key=lambda f: f.id):
                if f.construction_cost <= budget:
                    ids.append(f.id); budget -= f.construction_cost
            return pool, tuple(ids)
        # Preserve restricted DP only when its full exact table fits the remaining
        # allowance. Auto may select the established heuristic instead.
        remaining = max(1, self.policy.dp_cells-self._budget.used["dp_cells"])
        chosen, _, stats = select_infrastructure(replace(o, infrastructure=pool),
            replace(ip, max_dp_cells=min(ip.max_dp_cells, remaining)))
        for name, value in stats.items(): self.infrastructure_statistics[name] += value
        return pool, tuple(c.infrastructure_id for c in chosen)

    def _trial(self, original, o, removed, choice):
        charge()
        facilities = {f.id: f for f in o.infrastructure}
        construction = tuple(Construction(fid, o.time, o.time+facilities[fid].construction_time,
                                         facilities[fid].construction_cost) for fid in choice.facilities)
        base = Proposal(Plan(o.version, o.time, construction=construction))
        validate_schedule(o, base)
        shadow = _after_schedule(o, base)
        policy = self.allocation_policy or AllocationPolicy(horizon=o.planning_horizon)
        policy = replace(policy, horizon=min(policy.horizon, o.planning_horizon))
        projections = predict(shadow, policy.horizon, reserve_minutes=policy.reserve_minutes)
        pending = o.generated_missions-o.assigned_missions
        safety = predict(replace(shadow, missions=tuple(m for m in shadow.missions if m.id not in pending)),
                         policy.horizon, reserve_minutes=policy.reserve_minutes)
        export = {(p.location, p.resource): p.surplus for p in safety}
        requests, relaxed = [], {}
        if self.allocation:
            flow = allocate(shadow, projections, policy, resource_order=choice.resource_order,
                            excluded_sources=choice.excluded_sources)
            for key, value in dict(calls=1, augmentations=flow.augmentations, flow_nodes_expanded=flow.expanded,
                candidate_nodes=flow.candidate_nodes, candidate_edges=flow.candidate_edges,
                reduced_calls=int(flow.reduced)).items(): self.allocation_statistics[key] += value
            relaxed = flow.relaxed
            resources = {r.id: r for r in o.resources}
            largest = max((s.cargo_capacity-sum(resources[r].cargo_volume*q for r,q in s.cargo.items())
                           for s in o.spacecraft if s.id not in o.busy_ships), default=0)
            ids = {m.id for m in o.missions} | set(o.generated_missions)
            for shipment in flow.shipments:
                remaining, size = shipment.amount, largest//resources[shipment.resource].cargo_volume
                while size and remaining and len(requests) < policy.max_requests:
                    mid = f"proactive:{o.time}:{len(requests)}:{shipment.origin}:{shipment.destination}:{shipment.resource}"
                    while mid in ids: mid += ":next"
                    ids.add(mid)
                    q = min(remaining, size)
                    # Shortage onset is a preference; useful late relief remains
                    # eligible until the bounded horizon. Existing missions stay whole.
                    requests.append(Mission(mid, shipment.origin, shipment.destination, shipment.resource, q,
                        min(o.horizon, o.time+policy.horizon), 2 if resources[shipment.resource].essential else 1,
                        resources[shipment.resource].importance, release_time=o.time))
                    remaining -= q
        view = replace(o, missions=(*o.missions, *requests), generated_missions=o.generated_missions|{m.id for m in requests})
        rows = {(p.location, p.resource): p for p in projections}
        resources = {r.id: r for r in o.resources}
        scales = dict(o.resource_scales)
        screen = Screen(view)
        ranked, values = [], {}
        for m in view.missions:
            if m.id in view.assigned_missions: continue
            bound, alternatives = screen.mission(m)
            self.hybrid_statistics["screened_targets"] += 1
            if not alternatives:
                self.hybrid_statistics["impossible_targets"] += 1
                continue
            due, loss = m.deadline, F(str(m.priority))*F(str(m.importance))
            if m.id in view.generated_missions:
                p, r = rows[m.destination, m.cargo_type], resources[m.cargo_type]
                due = p.exhaustion if p.exhaustion is not None else p.end
                loss = (F(str(r.importance))*min(F(m.cargo_amount), p.unmet)/F(str(scales.get(r.id, 1)))
                        * (self.policy.essential_weight if r.essential else 1))
            u = urgency(loss, F(due)-o.time-bound, alternatives, self.policy.smoothing_minutes)
            if not self.policy.prediction: u = F(str(m.priority))*F(str(m.importance))
            values[m.id] = u
            ranked.append((-u, m.deadline, m.id, m))
        ranked.sort(key=lambda x: x[:3])
        keep = min(self.policy.targets, self.schedule_limits.missions) if self.policy.reduction else len(ranked)
        self.hybrid_statistics["target_omissions"] += max(0, len(ranked)-keep)
        order = [x[3] for x in ranked[:keep]]
        repair_missions = {m for j in original.pending_jobs if j.id in removed for m in j.cargo_assignments}
        # Selection uses urgency; ordering is independently ablatable for repair.
        if not self.policy.repair_order:
            repaired = sorted((m for m in order if m.id in repair_missions), key=lambda m:(-m.priority,-m.importance,m.deadline,m.id))
            iterator = iter(repaired)
            order = [next(iterator) if m.id in repair_missions else m for m in order]
        promoted = {mid: i for i,mid in enumerate(choice.promote)}
        order.sort(key=lambda m: promoted.get(m.id, len(promoted)))
        old_risk, old_excluded = self.risk_weight, getattr(self, "excluded_assignments", frozenset())
        self.risk_weight, self.excluded_assignments = choice.risk_weight, choice.excluded_assignments
        try:
            proposal = self.construct(view, base, order, export)
        finally:
            self.risk_weight, self.excluded_assignments = old_risk, old_excluded
        admitted = {mid for j in proposal.plan.jobs for mid in j.cargo_assignments}
        failed = tuple(dict.fromkeys((m.origin, m.cargo_type) for m in requests if m.id not in admitted))
        requests = tuple(m for m in requests if m.id in admitted)
        scheduled = defaultdict(int)
        for m in requests: scheduled[m.destination, m.cargo_type] += m.cargo_amount
        demands = tuple(AllocationDemand(o.time, p.end, p.location, p.resource, ceil(p.unmet),
            relaxed.get((p.location, p.resource), 0), scheduled[p.location,p.resource], scheduled[p.location,p.resource],
            ceil(p.unmet)-scheduled[p.location,p.resource], ceil(p.unmet)-p.demand) for p in projections if p.unmet)
        jobs, cancelled = retain_equivalent(original, proposal.plan.jobs, tuple(sorted(removed)))
        proposal = replace(proposal, plan=replace(proposal.plan, jobs=jobs, cancel_jobs=cancelled,
            transport_requests=requests, predicted_shortages=tuple(p.shortage(o.time) for p in projections if p.exhaustion is not None),
            allocation_demands=demands))
        valid = validate_schedule(original, proposal)
        value = self.evaluate(original, proposal, valid)
        unresolved = sum((values.get(m.id, F(0)) for m in order if m.id not in admitted), F(0))
        pressure = dict(transport=float(unresolved), allocation=float(unresolved), construction=float(unresolved))
        # Development still receives search when transport demand is already met.
        pressure["construction"] += sum(max(0., 1-float(o.time+f.construction_time)/max(1,o.horizon))
                                        for f in o.infrastructure if f.id not in o.started_facilities)
        self.hybrid_statistics["evaluated_plans"] += 1
        needs = tuple(sorted({p.resource for p in projections if p.demand}))
        return Trial(proposal, value, choice, tuple(m.id for m in order), failed, pressure, needs)

    def _neighbors(self, trial, pool):
        c = trial.choice
        transport, allocation, construction = [], [], []
        for i, mid in enumerate(trial.order[1:], 1):
            transport.append(replace(c, promote=(mid, trial.order[0])))
            if i >= 8: break
        for j in trial.proposal.plan.jobs:
            for mid, sid in j.cargo_assignments.items():
                transport.append(replace(c, excluded_assignments=frozenset(((mid, sid),))))
        for risk in (0, 3):
            if risk != c.risk_weight: transport.append(replace(c, risk_weight=risk))
        if self.policy.joint:
            donors = trial.failed_sources or tuple((m.origin, m.cargo_type) for m in trial.proposal.plan.transport_requests)
            for donor in donors:
                allocation.append(replace(c, excluded_sources=frozenset((donor,))))
            for r in trial.need_resources:
                allocation.append(replace(c, resource_order=(r,)))
            for fid in c.facilities:
                construction.append(replace(c, facilities=tuple(x for x in c.facilities if x != fid)))
            for f in pool:
                if f.id in c.facilities: continue
                construction.append(replace(c, facilities=tuple(sorted((*c.facilities, f.id)))))
                for old in c.facilities:
                    construction.append(replace(c, facilities=tuple(sorted((*[x for x in c.facilities if x != old], f.id)))))
        choices = dict(transport=transport, allocation=allocation, construction=construction)
        if hasattr(self, "neighbor_rng"):
            for rows in choices.values(): self.neighbor_rng.shuffle(rows)
        return choices

    def __call__(self, observation):
        self.hybrid_statistics["calls"] += 1
        self.scheduling_statistics["calls"] += 1
        self._path_bounds.prepare(observation.routes, self.scheduling_statistics, self.reuse_bounds)
        start = self.clock()
        incumbent = self._fallback(observation)
        check(observation.scoring is not None, "hybrid requires Simulator.observation() scoring context")
        config = observation.scoring.configuration
        self._budget = SearchBudget(config.budget.planning_seconds*(1-self.policy.reserve_fraction),
            self.policy.work_limits(), config.budget.memory_bytes, clock=self.clock, memory=self.memory)
        best_value, best_trial = None, None
        pool = ()
        effort = Effort()
        try:
            with self._budget.activate():
                best_value = self.evaluate(observation, incumbent)
                self._record(observation, "fallback", best_value.score, True, start)
                roots = set(incumbent.plan.cancel_jobs)
                roots.update(j.id for j in observation.pending_jobs if j.id in observation.reconsider_jobs
                             and not set(j.spacecraft_ids)&observation.fixed_busy_ships)
                if self.replanning_mode == "full":
                    roots.update(j.id for j in observation.pending_jobs if not set(j.spacecraft_ids)&observation.fixed_busy_ships)
                o, removed = released_observation(observation, tuple(sorted(roots)))
                pool, selected = self._facilities(o)
                choice = Choice(facilities=selected)
                seed = self._trial(observation, o, removed, choice)
                self._record(observation, "seed", max(best_value.score, seed.value.score), seed.value.score>best_value.score, start)
                if seed.value.score > best_value.score + 1e-10:
                    incumbent, best_value = seed.proposal, seed.value
                best_trial = seed
                visited = {choice}
                for _ in range(self.policy.trials):
                    charge()
                    choices = {k: [c for c in rows if c not in visited] for k, rows in self._neighbors(best_trial, pool).items()}
                    choices = {k: rows for k, rows in choices.items() if rows}
                    if not choices: break
                    kind = effort.choose(choices, best_trial.pressure, self.policy.adaptive)
                    variant = choices[kind][0]
                    visited.add(variant)
                    begin, gain, accepted = self.clock(), 0., False
                    self.hybrid_statistics["trials"] += 1
                    self.hybrid_statistics[kind+"_trials"] += 1
                    try:
                        candidate = self._trial(observation, o, removed, variant)
                        gain = candidate.value.score-best_value.score
                        if gain > 1e-10:
                            incumbent, best_value, best_trial = candidate.proposal, candidate.value, candidate
                            accepted = True
                            self.hybrid_statistics["accepted"] += 1
                    except ValidationError:
                        self.hybrid_statistics["invalid_trials"] += 1
                    effort.record(kind, gain, self.clock()-begin)
                    self._record(observation, kind, best_value.score, accepted, start)
        except SearchStopped:
            self.hybrid_statistics["budget_stops"] += 1
            self.hybrid_statistics["stopped_"+self._budget.reason] += 1
        except ValidationError:
            self.hybrid_statistics["invalid_seeds"] += 1
        # This reserve path deliberately cannot be interrupted by the search cap.
        # Every incumbent was independently validated before becoming visible.
        if best_value is not None and observation.infrastructure and self.infrastructure_policy.method != "off":
            end = min(observation.horizon, observation.time+observation.planning_horizon)
            eligible = sum(f.id not in observation.started_facilities and observation.time+f.construction_time <= end
                           and f.construction_cost <= observation.construction_budget for f in observation.infrastructure)
            decision = InfrastructureDecision(observation.time,end,"hybrid",False,
                tuple(c.infrastructure_id for c in incumbent.plan.construction),
                sum(c.cost for c in incumbent.plan.construction),best_value.score,
                "Joint heuristic; value is the whole-plan nominal CivilizationScore estimate, not independent facility utility. "
                "Restricted DP may seed the search; it does not certify this final decision.",eligible,max(0,eligible-len(pool)))
            incumbent = replace(incumbent,plan=replace(incumbent.plan,infrastructure_decisions=(decision,)))
        validate_schedule(observation, incumbent)
        if best_value is not None:
            self._record(observation, "return", best_value.score, False, start)
        for key, value in self._budget.used.items(): self.hybrid_statistics["work_"+key] += value
        self.allocation_statistics["requests"] += len(incumbent.plan.transport_requests)
        self.scheduling_statistics["replacements"] += len(incumbent.plan.cancel_jobs)
        self.states += sum(self._budget.used[k] for k in ("path_generated", "flow_nodes", "dp_cells"))
        self.graph_nodes += sum(self._budget.used[k] for k in ("path_expanded", "bound_nodes", "flow_nodes"))
        self.candidates += self._budget.used["schedule_candidates"] + self._budget.used["evaluations"]
        return incumbent
