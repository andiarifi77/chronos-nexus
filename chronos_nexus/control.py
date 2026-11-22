"""Public-state meta-selection with shared remaining budgets and safe incumbents."""

from collections import Counter
from dataclasses import dataclass, replace
from random import Random
from time import perf_counter

from .allocation import AllocationPolicy
from .hybrid import HybridPolicy, HybridScheduler
from .infrastructure import InfrastructurePolicy
from .output import ControlDecision
from .prediction import predict
from .schedule_validation import validate_schedule
from .search_budget import SearchBudget, SearchStopped, charge
from .simulation_metrics import peak_memory_bytes
from .uncertainty import UncertaintyPolicy, adjusted_evaluation, stream_seed
from .horizon import evaluate
from .validation import ValidationError, check


@dataclass(frozen=True)
class ControlPolicy:
    mode: str = "adaptive"
    fixed_algorithm: str = "greedy"
    target_quality: float = 75.
    uncertainty: bool = True
    trace_limit: int = 256

    def __post_init__(self):
        check(self.mode in ("adaptive","fixed"),"unknown control mode")
        check(self.fixed_algorithm in ("fast","greedy","hybrid"),"unknown fixed algorithm")
        check(type(self.target_quality) in (int,float) and -100 <= self.target_quality <= 100,"invalid target quality")
        check(type(self.uncertainty) is bool,"invalid uncertainty flag")
        check(type(self.trace_limit) is int and self.trace_limit>0,"invalid control trace limit")


class AdaptivePlanner:
    """Algorithm choices depend only on public signals and measured past effort."""
    def __init__(self, *, policy=None, allocation=True, allocation_policy=None, infrastructure_policy=None,
                 limits=None, replanning="incremental", planner_seed=0, clock=perf_counter, memory=peak_memory_bytes):
        from .scheduling import SchedulingLimits
        self.policy = policy or ControlPolicy()
        check(type(planner_seed) is int,"planner seed must be an integer")
        check(type(allocation) is bool,"allocation flag must be boolean")
        self.allocation = allocation
        self.allocation_policy = allocation_policy or AllocationPolicy()
        self.infrastructure_policy = infrastructure_policy or InfrastructurePolicy()
        self.limits = limits or SchedulingLimits()
        self.replanning_mode, self.opportunity_limit = replanning, 12
        self.clock, self.memory, self.guard = clock, memory, None
        self._rng = Random(stream_seed(planner_seed,"planner"))
        self._backoff = 1.
        self.control_statistics, self.control_trace = Counter(), []
        self.graph_nodes = self.states = self.candidates = 0
        for name in ("allocation_statistics","scheduling_statistics","infrastructure_statistics","hybrid_statistics"):
            setattr(self,name,Counter())

    def bind_run(self, guard): self.guard = guard

    def use_region(self, site_count, budget):
        if self.policy.mode != "adaptive" or site_count < 64 or self.infrastructure_policy.method == "dp":
            return False
        self._regional_budget = budget
        return True

    def _regional(self, o):
        from .planning import Proposal
        from .output import Plan
        from .infrastructure import select_infrastructure
        config = self._regional_budget
        allowance = min(self.guard.remaining(), config.planning_seconds)
        budget = SearchBudget(allowance * .9, HybridPolicy().work_limits(), config.memory_bytes,
                              clock=self.clock, memory=self.memory)
        incumbent = Proposal(Plan(o.version, o.time))
        up = UncertaintyPolicy() if self.policy.uncertainty else None
        planner = self._planner("fast", up)
        if planner.infrastructure_policy.method == "auto":
            planner.infrastructure_policy = replace(planner.infrastructure_policy, method="greedy")
        try:
            with budget.activate():
                # Finish a cheap construction incumbent before the transport search.
                if o.infrastructure and planner.infrastructure_policy.method == "greedy":
                    items, decision, stats = select_infrastructure(o, planner.infrastructure_policy)
                    seed = Proposal(replace(incumbent.plan, construction=items, infrastructure_decisions=(decision,)))
                    validate_schedule(o, seed)
                    incumbent = seed
                    self.infrastructure_statistics.update(stats)
                candidate = planner(o)
                validate_schedule(o, candidate)
                incumbent = candidate
        except SearchStopped:
            self.control_statistics["budget_stops"] += 1
        except ValidationError:
            self.control_statistics["invalid_trials"] += 1
        finally:
            self._merge(planner)
        self.control_statistics["calls"] += 1
        self.control_statistics["selected_fast"] += 1
        for name, count in budget.used.items():
            self.control_statistics["work_"+name] += count
        return incumbent

    def _features(self, o):
        rows = predict(o,min(o.planning_horizon,self.allocation_policy.horizon),reserve_minutes=self.allocation_policy.reserve_minutes)
        imminent = sum(p.unmet>0 and (p.exhaustion is None or p.exhaustion-o.time <= 60) for p in rows)
        missions = [m for m in o.missions if m.id not in o.assigned_missions]
        urgent = imminent+sum(m.deadline-o.time <= 60 for m in missions)
        uncertainty = 0.
        for e in o.routes:
            charge("screening")
            variance = sum(float(x.probability.fraction)*(float(x.multiplier.fraction)-1)**2 for x in e.travel_distribution)
            uncertainty += 1-e.reliability+variance**.5
        uncertainty /= max(1,len(o.routes))
        uncertainty += sum(1-s.reliability for s in o.spacecraft)/max(1,len(o.spacecraft))
        pending = len(o.pending_jobs)
        projects = sum(f.id not in o.started_facilities for f in o.infrastructure)
        return dict(size=len(o.routes)+len(o.missions)*max(1,len(o.spacecraft)),urgency=urgent,
                    uncertainty=uncertainty,targets=len(missions),projects=projects,pending=pending)

    def choose(self, features, allowance, headroom, score):
        if self.policy.mode == "fixed": return self.policy.fixed_algorithm, "fixed comparison policy"
        if allowance < .025 or headroom < .05: return "hold", "reserve time/memory for safe output"
        if not (features["targets"] or features["projects"] or features["pending"] or features["urgency"]):
            return "hold", "no public opportunities require search"
        if features["size"] > 20000 or features["targets"] > 256 or headroom < .2:
            return "fast", "large candidate product or limited memory headroom"
        gap = self.policy.target_quality-score
        if gap <= 1e-10: return "hold", "validated estimate reached target quality"
        if allowance < .2 or self._backoff < .5:
            return "fast", "limited remaining allowance or previous exhaustion"
        if features["uncertainty"] >= .3 and not features["projects"]:
            return "greedy", "uncertainty favors focused reliability-aware scheduling"
        if (features["size"] <= 2000 and gap >= 3 and allowance >= .3
                and (features["projects"] or features["urgency"] or features["pending"])):
            return "hybrid", "joint opportunities and target gap justify bounded repair"
        return "greedy", "bounded order search fits current state and allowance"

    def _planner(self, kind, uncertainty, scale=1.):
        from .scheduling import GreedyScheduler
        profiles = {"fast":(16,8,80,0,4),"greedy":(32,16,300,4,8),"hybrid":(64,32,500,12,16)}
        missions, units, states, trials, caches = profiles[kind]
        limits = replace(self.limits,missions=min(self.limits.missions,max(1,int(missions*scale))),
            units=min(self.limits.units,units),path_states=min(self.limits.path_states,max(1,int(states*scale))),
            path_generated=min(self.limits.path_generated,max(3,int(states*scale)*3)),
            local_trials=min(self.limits.local_trials,int(trials*scale)),bound_caches=min(self.limits.bound_caches,caches))
        ip = replace(self.infrastructure_policy,max_dp_cells=min(self.infrastructure_policy.max_dp_cells,
            20000 if kind=="fast" else 200000),max_candidates=min(self.infrastructure_policy.max_candidates,missions),
            local_trials=min(self.infrastructure_policy.local_trials,trials*4))
        kwargs = dict(allocation=self.allocation,allocation_policy=self.allocation_policy,infrastructure_policy=ip,limits=limits,
                      replanning=self.replanning_mode,uncertainty_policy=uncertainty)
        if kind == "hybrid":
            return HybridScheduler(policy=HybridPolicy(trials=max(1,int(trials*scale)),targets=limits.missions,
                facilities=min(16,limits.missions)),**kwargs)
        return GreedyScheduler(**kwargs)

    def _merge(self, planner):
        for name in ("allocation_statistics","scheduling_statistics","infrastructure_statistics","hybrid_statistics"):
            getattr(self,name).update(getattr(planner,name,{}))
        self.states += planner.states; self.graph_nodes += planner.graph_nodes; self.candidates += planner.candidates

    def __call__(self, o):
        if o.scoring is None and hasattr(self, "_regional_budget"):
            return self._regional(o)
        self.control_statistics["calls"] += 1
        check(o.scoring is not None,"adaptive control requires a public scoring snapshot")
        start, config = self.clock(), o.scoring.configuration
        allowance = config.budget.planning_seconds
        if self.guard is not None: allowance = min(allowance,self.guard.remaining())
        memory = self.memory()
        headroom = max(0.,1-(memory or 0)/config.budget.memory_bytes)
        # Same safety-only path as PBR, outside speculative search interruption.
        helper = HybridScheduler(allocation=False)
        incumbent = helper._fallback(o)
        best = None
        features = dict(size=len(o.routes),urgency=0,uncertainty=0.,targets=0,projects=0,pending=len(o.pending_jobs))
        kind, reason = "hold", "insufficient search allowance"
        hp = HybridPolicy()
        budget = SearchBudget(allowance*.9,hp.work_limits(),config.budget.memory_bytes,clock=self.clock,memory=self.memory)
        try:
            with budget.activate():
                features = self._features(o)
                up = UncertaintyPolicy() if self.policy.uncertainty else None
                score = (lambda p: adjusted_evaluation(o,p,policy=up)) if up is not None else (lambda p: evaluate(o,p))
                best = score(incumbent)
                kind, reason = self.choose(features,allowance,headroom,best.score)
                # An inexpensive validated seed precedes richer search, preserving
                # useful new actions if the selected refinement is interrupted.
                stages = [] if kind=="hold" else (["fast",kind] if kind!="fast" else ["fast"])
                for stage in stages:
                    charge()
                    if (self.policy.mode=="adaptive" and best.score >= self.policy.target_quality): break
                    scale = self._backoff if self.policy.mode=="adaptive" else 1.
                    planner = self._planner(stage,up,scale)
                    # Separate planner stream orders bounded same-operator trial
                    # alternatives; it never reads an outcome seed or draw.
                    if stage=="hybrid":
                        planner.neighbor_rng = Random(self._rng.getrandbits(128))
                    limited = replace(o,scoring=replace(o.scoring,configuration=replace(config,
                        budget=replace(config.budget,planning_seconds=max(.000001,min(allowance,budget.deadline-self.clock()))))))
                    try:
                        candidate = planner(limited)
                        validate_schedule(o,candidate)
                        value = score(candidate)
                        self.control_statistics[stage+"_completed"] += 1
                        if value.score > best.score+1e-10:
                            incumbent,best = candidate,value
                            self.control_statistics["accepted"] += 1
                    finally: self._merge(planner)
                self._backoff = min(1.,self._backoff+.1)
        except SearchStopped:
            self.control_statistics["budget_stops"] += 1
            self._backoff = max(.25,self._backoff*.5)
        except ValidationError:
            self.control_statistics["invalid_trials"] += 1
        validate_schedule(o,incumbent)
        self.control_statistics["selected_"+kind] += 1
        for key,value in budget.used.items(): self.control_statistics["work_"+key] += value
        if len(self.control_trace)<self.policy.trace_limit:
            self.control_trace.append(ControlDecision(o.time,kind,reason,allowance,features["size"],features["urgency"],
                features["uncertainty"],headroom,self.policy.target_quality,None if best is None else best.score,
                self.clock()-start,dict(budget.used)))
        else: self.control_statistics["trace_omitted"] += 1
        return incumbent
