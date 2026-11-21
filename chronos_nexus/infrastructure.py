"""Horizon-valued construction portfolios; exact only for independent cases."""

from collections import defaultdict
from dataclasses import dataclass, replace
from fractions import Fraction as F
from functools import lru_cache

from .construction import rate_timeline
from .knapsack import Item, exact_knapsack, greedy_knapsack
from .output import Construction, InfrastructureDecision
from .prediction import _project, promise_events
from .schedule_validation import StockBudget
from .validation import ValidationError, check
from .search_budget import charge


@dataclass(frozen=True)
class InfrastructurePolicy:
    method: str = "auto"
    max_dp_cells: int = 2_000_000
    max_candidates: int = 256
    local_trials: int = 96
    window: int = 12

    def __post_init__(self):
        check(self.method in ("auto", "dp", "greedy", "id", "off"), "unknown infrastructure method")
        for value in (self.max_dp_cells, self.max_candidates, self.window):
            check(type(value) is int and value > 0, "infrastructure limits must be positive integers")
        check(type(self.local_trials) is int and self.local_trials >= 0, "invalid infrastructure trial limit")


def _asset_only(f):
    return not (f.materials or f.production_delta or f.consumption_delta or f.population_impact or f.enables_refueling)


class Portfolio:
    """Site-separable nominal objective, including joint clipping and demand.

    Resource utility = importance/scale * (ending stock - 10*unmet - waste).
    Added population, technology, defense and strategy have unit weight, averaged
    over the planning window. Available refueling has weight five. This declared
    proxy is not the simulator's CivilizationScore or a stochastic optimum.
    """
    def __init__(self, observation, facilities):
        self.o = observation
        self.end = min(observation.horizon, observation.time + observation.planning_horizon)
        self.by_id = {f.id: f for f in facilities}
        self.sites = {v.id: v for v in observation.locations}
        self.raw = {(v,r):q for v,r,q in observation.physical_inventory}
        scales = dict(observation.resource_scales)
        self.weights = {r.id: F(str(r.importance))/F(str(scales.get(r.id, 1))) for r in observation.resources}
        self.transfers = promise_events(observation, self.end)
        self.local = {}
        building, basis, withdrawals, promises = (defaultdict(list) for _ in range(4))
        for f, t in observation.building_facilities: building[f.location].append((f,t))
        for row in observation.consumption_basis: basis[row[0]].append(row)
        for row in observation.schedule_withdrawals: withdrawals[row[1]].append(row)
        for p in observation.delivery_promises: promises[p.origin].append(p)
        for v in observation.locations:
            self.local[v.id] = replace(observation, locations=(v,), building_facilities=tuple(building[v.id]),
                                      consumption_basis=tuple(basis[v.id]), schedule_withdrawals=tuple(withdrawals[v.id]),
                                      delivery_promises=tuple(promises[v.id]))
        # A per-call bound; the cache never retains previous observations.
        self.site_value = lru_cache(maxsize=512)(self._site_value)

    def _site_value(self, location, ids):
        charge("portfolio_evaluations")
        o, site = self.local[location], self.sites[location]
        facilities = [self.by_id[i] for i in ids]
        builds = tuple((f, o.time+f.construction_time) for f in facilities)
        materials = defaultdict(int)
        for f in facilities:
            for r,q in f.materials.items(): materials[r] += q
        try:
            rates = rate_timeline(o, builds, strict=bool(ids))
            stock = StockBudget(replace(o, building_facilities=(*o.building_facilities, *builds)))
            for r,q in materials.items(): stock.take(location, r, q, o.time)
            if ids:
                for v,r in tuple(stock.latest): stock.take(v, r, 0, o.time)
        except ValidationError:
            return None
        utility = F(0)
        for r, inv in site.resources.items():
            initial = self.raw.get((location,r), F(inv.stock)) - materials[r]
            _, unmet, waste, ending, _, _ = _project(initial, inv.capacity, inv.production.fraction,
                    inv.consumption.fraction, inv.available, o.time, self.end,
                    self.transfers[location,r], rates[location,r])
            utility += self.weights[r] * (ending - 10*unmet - waste)
        window = max(1, self.end-o.time)
        for f, t in builds:
            active = F(max(0,self.end-t), window)
            utility += active * (f.population_impact + F(str(f.technology_delta))
                                + F(str(f.defense_delta)) + F(str(f.strategic_value)))
        ready = o.time if site.refueling else min((t for f,t in (*o.building_facilities,*builds)
                                                   if f.enables_refueling), default=self.end)
        utility += 5*F(max(0,self.end-ready), window)
        return utility

    def evaluate(self, ids):
        groups = defaultdict(list)
        for i in ids: groups[self.by_id[i].location].append(i)
        value = F(0)
        for location, group in groups.items():
            joint = self.site_value(location, tuple(sorted(group)))
            if joint is None: return None
            value += joint - self.site_value(location, ())
        return value

    def baseline_feasible(self, location):
        """A fixing project must not unlock supposedly independent asset items."""
        o = self.local[location]
        try:
            rate_timeline(o, strict=True)
            stock = StockBudget(o)
            for v,r in tuple(stock.latest): stock.take(v,r,0,o.time)
        except ValidationError:
            return False
        return True


def select_infrastructure(observation, policy=None):
    """Select starts now; returns constructions, explicit quality report, counters.

    Independence is certified conservatively: per site there is at most one
    non-asset candidate. Pure additive asset candidates cannot interact with it.
    All remaining constraints are site-local except the integer credit budget.
    """
    policy = policy or InfrastructurePolicy()
    check(policy.method not in ("id", "off"), "id/off policies are handled by the planner")
    end = min(observation.horizon, observation.time + observation.planning_horizon)
    candidates = tuple(f for f in observation.infrastructure if f.id not in observation.started_facilities
                       and observation.time+f.construction_time < end and f.construction_cost <= observation.construction_budget)
    portfolio = Portfolio(observation, candidates)
    counts = defaultdict(int)
    for f in candidates:
        if not _asset_only(f): counts[f.location] += 1
    independent = (all(n <= 1 for n in counts.values())
                   and all(portfolio.baseline_feasible(v) for v in {f.location for f in candidates}))
    items = []
    # Do not discard individually infeasible projects in interacting cases:
    # another same-time project's rate effects can make the pair feasible.
    for f in candidates:
        value = portfolio.evaluate((f.id,))
        if value is None and independent: continue
        items.append(Item(f.id, f.construction_cost, F(0) if value is None else value))
    positive = [i for i in items if i.value > 0 and i.cost > 0]
    cells = len(positive)*(min(observation.construction_budget, sum(i.cost for i in positive))+1)
    use_dp = independent and cells <= policy.max_dp_cells and policy.method != "greedy"
    if policy.method == "dp":
        check(independent, "exact DP requires independent projects; use auto or greedy for interacting effects")
        check(cells <= policy.max_dp_cells, "exact DP cell limit exceeded; use auto or greedy")
    reduced = 0
    if use_dp:
        selected = exact_knapsack(items, observation.construction_budget, max_cells=policy.max_dp_cells)
        reason = "Independent fixed horizon values; only integer credits couple eligible projects."
    else:
        if len(items) > policy.max_candidates:
            items.sort(key=lambda i: (i.cost != 0, -i.value/max(1,i.cost), -i.value, i.id))
            reduced = len(items)-policy.max_candidates
            items = items[:policy.max_candidates]
        selected = greedy_knapsack(items, observation.construction_budget, evaluate=portfolio.evaluate,
                                   max_trials=policy.local_trials, window=policy.window)
        reason = ("Interacting site effects or material constraints." if not independent else
                  "Independent case; requested heuristic or exact DP exceeds cell limit.")
        if reduced: reason += f" Candidate reduction omitted {reduced} projects."
    construction = tuple(Construction(i, observation.time, observation.time+portfolio.by_id[i].construction_time,
                                      portfolio.by_id[i].construction_cost) for i in selected.ids)
    report = InfrastructureDecision(observation.time, end, selected.algorithm, selected.exact, selected.ids,
                                    selected.cost, float(selected.value), reason, len(candidates), reduced)
    return construction, report, dict(candidates=len(candidates), states=selected.states, trials=selected.trials,
                                     improvements=selected.improvements, omitted=reduced,
                                     dp_calls=int(use_dp), greedy_calls=int(not use_dp))
