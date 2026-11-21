"""Approved independent traversal model and bounded public probability analysis.

Outcome streams are simulator-private; probability analysis reads only published
distributions. Equal keyed traversals share uniforms across policies, not futures.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction as F
from functools import lru_cache
from hashlib import sha256
from math import ceil, lcm, log
from random import Random

from .search_budget import charge
from .validation import check


def stream_seed(seed, domain, *key):
    import json
    payload = json.dumps(("chronos-outcomes-v2", seed, domain, key), separators=(",", ":"))
    return int.from_bytes(sha256(payload.encode()).digest(), "big")


class OutcomeStreams:
    """Independent duration/route/ship draws keyed by (ship, route, occurrence).

    Rational randrange sampling preserves the supplied probabilities without a
    floating-point CDF. Only ordinal counters are retained, never future draws.
    """
    def __init__(self, seed):
        check(type(seed) is int, "outcome seed must be an integer")
        self._seed, self._visits = seed, Counter()
        self.statistics = Counter()

    def traversal(self, edge, ship, speed=None):
        pair = ship.id, edge.id
        number = self._visits[pair]
        self._visits[pair] += 1
        key = (*pair, number)
        multiplier = F(1)
        if edge.travel_distribution:
            denominator = lcm(*(x.probability.denominator for x in edge.travel_distribution))
            draw = Random(stream_seed(self._seed, "duration", *key)).randrange(denominator)
            cumulative = 0
            for outcome in edge.travel_distribution:
                cumulative += outcome.probability.numerator*(denominator//outcome.probability.denominator)
                if draw < cumulative:
                    multiplier = outcome.multiplier.fraction
                    break
            self.statistics["duration_draws"] += 1
        survives = []
        for domain, probability in (("route", edge.reliability), ("spacecraft", ship.reliability)):
            p = F(str(probability))
            alive = Random(stream_seed(self._seed, domain, *key)).randrange(p.denominator) < p.numerator
            survives.append(alive)
            self.statistics[domain+"_trials"] += 1
            self.statistics[domain+"_failures"] += not alive
        self.statistics["traversals"] += 1
        duration = max(1, ceil(F(edge.travel_time)*multiplier/F(str(ship.speed if speed is None else speed))))
        reason = "" if all(survives) else ("route transit failure" if not survives[0] else "spacecraft transit failure")
        return duration, all(survives), reason


@dataclass(frozen=True)
class UncertaintyPolicy:
    reliability_weight: float = 20.
    delay_weight: float = 1.
    min_survival: float = .05
    min_on_time: float = .5
    states: int = 256

    def __post_init__(self):
        for name in ("reliability_weight", "delay_weight"):
            value = getattr(self, name)
            check(type(value) in (int,float) and 0 <= value < float("inf"), f"invalid {name}")
        for name in ("min_survival", "min_on_time"):
            value = getattr(self, name)
            check(type(value) in (int,float) and 0 <= value <= 1, f"invalid {name}")
        check(type(self.states) is int and self.states > 0, "invalid probability state cap")


@lru_cache(maxsize=128)
def travel_distribution(minutes, distribution, speed, members=1):
    """Exact rounded duration, conditional on all original members surviving.

    Fleet members have independent durations and synchronize to their maximum.
    This all-survive model is conservative for individual surviving deliveries.
    """
    values = defaultdict(F)
    for multiplier, probability in distribution or ((F(1), F(1)),):
        values[max(1, ceil(F(minutes)*multiplier/speed))] += probability
    rows, cumulative, previous = [], F(0), F(0)
    for time, probability in sorted(values.items()):
        cumulative += probability
        cdf = cumulative**members
        rows.append((time, cdf-previous))
        previous = cdf
    return tuple(rows)


def edge_distribution(edge, speed, members=1):
    return travel_distribution(edge.travel_time,
        tuple((x.multiplier.fraction, x.probability.fraction) for x in edge.travel_distribution), F(str(speed)), members)


def edge_preferences(edge, members):
    speed = min(F(str(s.speed)) for s in members)
    distribution = edge_distribution(edge, speed, len(members))
    mean = sum(t*p for t,p in distribution)
    variance = sum(p*(t-mean)**2 for t,p in distribution)
    loss = sum(-log(edge.reliability)-log(s.reliability) for s in members)
    nominal = max(1, ceil(F(edge.travel_time)/speed))
    # Nonnegative preference; rounded means can exceed the reference duration.
    return loss, max(0., float(mean)-nominal) + float(variance)**.5


@dataclass(frozen=True)
class ProbabilityReport:
    survival: F
    on_time_given_survival: F
    completion: tuple
    exact: bool
    states: int

    @property
    def success(self): return self.survival*self.on_time_given_survival


def _reduce(distribution, limit):
    if len(distribution) <= limit: return distribution, True
    rows = sorted(distribution.items())
    size = ceil(len(rows)/limit)
    reduced = {}
    for start in range(0,len(rows),size):
        group = rows[start:start+size]
        reduced[group[-1][0]] = sum((p for _,p in group), F(0))
    return reduced, False  # round completion times UP; never claim exactness


def job_probability(o, job, jobs=(), policy=None):
    """Bounded timing replay of a whole job and its pending ancestor prefix.

    A single predecessor chain is convolved exactly until state coarsening is
    needed. A branching dependency graph uses worst-support ancestor finish times
    and is explicitly conservative. No sampled progress/unknown ETA is inferred.
    """
    policy = policy or UncertaintyPolicy()
    by_id = {j.id:j for j in (*jobs, job)}
    required, visiting = set(), [job.id]
    while visiting:
        jid = visiting.pop()
        if jid in required or jid not in by_id: continue
        required.add(jid); visiting.extend(by_id[jid].predecessors)
    if any(p in o.active_job_ids and p not in by_id for jid in required for p in by_id[jid].predecessors):
        # No sampled arrival, residual travel law or unknown recovery time is
        # available. Zero is a safe lower bound, not an exact forecast of failure.
        return ProbabilityReport(F(1),F(0),((o.horizon+1,F(1)),),False,0)
    routes, ships = {e.id:e for e in o.routes}, {s.id:s for s in o.spacecraft}
    missions = {m.id:m for m in o.missions}
    survival, exact, states = F(1), True, 0
    finishes = {}
    for current in sorted((by_id[j] for j in required),key=lambda j:(j.start,j.id)):
        parents = [finishes[p] for p in current.predecessors if p in finishes]
        if len(parents) <= 1:
            distribution = parents[0] if parents else {current.start:F(1)}
        else:
            distribution = {max(max(p) for p in parents):F(1)}
            exact = False
        members = [ships[s] for s in current.spacecraft_ids]
        speed = min(F(str(s.speed)) for s in members)
        for step in current.steps:
            if step.kind == "travel":
                edge = routes[step.route_id]
                for ship in members: survival *= F(str(edge.reliability))*F(str(ship.reliability))
                durations = edge_distribution(edge,speed,len(members))
            else:
                durations = ((step.end-step.start,F(1)),)
            future = defaultdict(F)
            for time, p in distribution.items():
                for duration, q in durations:
                    charge("uncertainty_states")
                    states += 1
                    future[max(time,step.start)+duration] += p*q
            distribution, complete = _reduce(future,policy.states)
            exact &= complete
        finishes[current.id] = distribution
    deadline = min(o.horizon, *(missions[mid].deadline for mid in job.cargo_assignments))
    distribution = finishes[job.id]
    on_time = sum((p for t,p in distribution.items() if t <= deadline), F(0))
    return ProbabilityReport(survival,on_time,tuple(sorted(distribution.items())),exact,states)


def adjusted_evaluation(o, proposal, validated=None, *, policy=None):
    """Risk-adjusted nominal score, NOT expected nonlinear CivilizationScore."""
    from dataclasses import replace
    from .horizon import evaluate
    from .simulation_metrics import mission_weight
    nominal = evaluate(o,proposal,validated)
    view = replace(o,missions=(*o.missions,*proposal.plan.transport_requests),
                   generated_missions=o.generated_missions|{m.id for m in proposal.plan.transport_requests})
    missions = {m.id:m for m in view.missions}
    removed = set(proposal.plan.cancel_jobs)
    jobs = tuple(j for j in o.pending_jobs if j.id not in removed)+proposal.plan.jobs
    end = min(o.horizon,o.time+o.planning_horizon)
    cohort = {m.id:m for m,_ in o.scoring.mission_status if m.deadline <= end}
    cohort.update((m.id,m) for m in o.missions if m.id not in o.generated_missions and m.deadline <= end)
    total = sum(mission_weight(m) for m in cohort.values())
    penalty, relief = 0., F(0)
    weights = {r.id:F(str(r.importance))/F(str(dict(o.resource_scales).get(r.id,1))) for r in o.resources}
    demand = sum(i.consumption.fraction*(end-o.time)*weights[r]
                 for v in o.locations for r,i in v.resources.items())
    for job in jobs:
        if job.end > end: continue
        probability = job_probability(view,job,jobs,policy)
        failure = 1-probability.success
        for mid in job.cargo_assignments:
            if mid not in missions: continue
            m = missions[mid]
            if mid in cohort and total: penalty += 20*float(failure*mission_weight(m)/total)
            if mid in view.generated_missions: relief += failure*m.cargo_amount*weights[m.cargo_type]
    penalty += 25*float(min(F(1),relief/max(F(1),demand)))
    return replace(nominal,score=nominal.score-penalty)
