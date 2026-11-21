"""Public, nominal horizon evaluation for hybrid trials.

Replays known transfers and completions with the simulator's resource/mortality
integrator. No private event queue, sampled arrival, recovery time or RNG enters
this evaluator. Nominal success is an estimate, not a stochastic guarantee.
"""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction as F

from .accounting import Ledger, Site
from .construction import apply_effects
from .schedule_validation import released_observation, validate_schedule
from .search_budget import charge
from .simulation_metrics import score_formula,mission_weight,resource_total
from .reservations import duration
from .validation import check


@dataclass(frozen=True)
class PublicScore:
    configuration: object
    rows: tuple
    deaths: int
    admitted: int
    initial_economy: float
    initial_science: float
    mission_status: tuple  # revealed exogenous Mission/status pairs only
    discovered: frozenset
    received: tuple
    death_remainders: tuple
    transport: float
    risk: float


def public_score(sim):
    return PublicScore(sim.config,
        tuple((name, tuple(row.items())) for name, row in sim.ledger.rows.items()),
        sim.ledger.deaths, sim.ledger.admitted, sim._initial_economy, sim._initial_science,
        tuple((m, sim.status[m.id]) for m in sim.missions.values() if m.id not in sim.generated_missions),
        frozenset(sim.discovered),
        tuple((v.model.id, tuple(v.received.items())) for v in sim.sites.values()),
        tuple((v.model.id, v.death_remainder) for v in sim.sites.values()),
        sim.operating_cost + sim.fuel_burned * sim.config.score_scales.fuel_credit_price, sim.risk)


@dataclass(frozen=True)
class HorizonValue:
    score: float
    shortages: tuple
    completed: frozenset


def evaluate(o, proposal, validated=None):
    """Score the same bounded horizon and historical cohort for every trial."""
    charge("evaluations")
    check(o.scoring is not None, "hybrid requires a public scoring snapshot")
    if validated is None:
        validated = validate_schedule(o, proposal)
    view, _ = released_observation(o, proposal.plan.cancel_jobs)
    context = o.scoring
    config, scales = context.configuration, context.configuration.score_scales
    end = min(o.horizon, o.time + o.planning_horizon)
    resources = {r.id: r for r in o.resources}
    sites = {v.id: Site.create(v) for v in o.locations}
    raw = {(v, r): F(q) for v, r, q in o.physical_inventory}
    basis = {(v, r): (p, fixed) for v, r, p, fixed in o.consumption_basis}
    remainders, received = dict(context.death_remainders), dict(context.received)
    ledger = Ledger(resources)
    ledger.rows = {name: dict(row) for name, row in context.rows}
    ledger.deaths, ledger.admitted = context.deaths, context.admitted
    for v, site in sites.items():
        site.death_remainder = remainders.get(v, F(0))
        site.received.update(received.get(v, ()))
        for r, stock in site.stock.items():
            stock.amount = raw.get((v, r), stock.amount)
            if (v, r) in basis:
                stock.per_person, stock.fixed_consumption = basis[v, r]
    events, completions = defaultdict(list), defaultdict(list)
    facilities = {f.id: f for f in o.infrastructure}
    for f, at in view.building_facilities:
        completions[f.location, at].append(f)
    for c in proposal.plan.construction:
        f = facilities[c.infrastructure_id]
        completions[f.location, c.completion].append(f)
        for r, q in f.materials.items(): events[f.location].append((o.time, 2, r, -q))
    for (v, at), builds in completions.items():
        if at <= end: events[v].append((at, 0, "", tuple(builds)))
    for _, v, r, q, at in (*view.schedule_withdrawals, *validated.withdrawals):
        events[v].append((max(o.time, at), 2, r, -q))
    ships = {s.id: s for s in o.spacecraft}
    for refill in proposal.refuels:
        events[ships[refill.spacecraft_id].location].append((o.time, 2, "fuel", -refill.amount))
    completed = {m.id for m, status in context.mission_status if status == "completed"}
    missions = {m.id: m for m in (*o.missions, *proposal.plan.transport_requests)}
    promises = {p.mission_id: p for p in view.delivery_promises}
    for p in promises.values():
        if not p.loaded and p.mission_id not in view.scheduled_mission_ids:
            events[p.origin].append((max(o.time, p.departure), 2, p.resource, -p.amount))
        if p.arrival is not None and o.time <= p.arrival <= end:
            events[p.destination].append((p.arrival, 1, p.resource, p.amount))
            m = missions.get(p.mission_id)
            if m is not None and p.arrival <= m.deadline: completed.add(m.id)
    for job in proposal.plan.jobs:
        for mid in job.cargo_assignments:
            m = missions[mid]
            if job.end <= end:
                events[m.destination].append((job.end, 1, m.cargo_type, m.cargo_amount))
                completed.add(mid)
    transport, risk = context.transport, context.risk
    routes = {e.id: e for e in o.routes}
    # Public nominal future travel only. Unknown active ETAs earn no completion
    # credit and do not invent a recovery or a remaining journey duration.
    active = {row[0].id: row for row in o.active_progress}
    jobs = (*view.pending_jobs, *proposal.plan.jobs, *(row[0] for row in o.active_progress
                if all(mid in promises and promises[mid].arrival is not None for mid in row[0].cargo_assignments)))
    for job in jobs:
        progress = active.get(job.id)
        for index, step in enumerate(job.steps):
            if step.kind != "travel" or step.end <= o.time or step.start >= end: continue
            if progress and index < progress[1]: continue
            e = routes[step.route_id]
            minutes = max(0, min(end, step.end) - max(o.time, step.start))
            entered = bool(progress and index == progress[1] and progress[2])
            members = [ships[s] for s in job.spacecraft_ids if s in ships]
            transport += sum(s.operating_cost * minutes for s in members)
            if not entered: transport += e.fuel * len(members) * scales.fuel_credit_price
            risk += e.risk * minutes * len(members)
    for a in view.commitments:
        p = promises.get(a.mission_id)
        if p is None or p.arrival is None or a.spacecraft_id not in ships: continue
        ship, at = ships[a.spacecraft_id], a.departure
        for eid in a.route_ids:
            e = routes[eid]
            finish = at+duration(e, ship)
            minutes = max(0, min(end, finish)-max(o.time, at))
            transport += ship.operating_cost*minutes
            risk += e.risk*minutes
            if o.time <= at < end and not (at == o.time and p.loaded):
                transport += e.fuel*scales.fuel_credit_price
            at = finish
    essential = {r.id for r in o.resources if r.essential}
    deficits = []
    for v, site in sites.items():
        charge()
        before = dict(ledger.rows["shortage"])
        at = o.time
        for time, order, resource, value in sorted(events[v], key=lambda x: x[:3]):
            if time > end: continue
            ledger.integrate(site, time - at, essential, F(str(config.mortality_per_day)))
            at = time
            if order == 0:
                apply_effects(site, value)
                ledger.admitted += sum(f.population_impact for f in value)
            else:
                stock = site.stock[resource]
                stock.amount += value
                if value > 0:
                    site.received[resource] += value
                    ledger.add("waste", resource, max(F(0), stock.amount - stock.capacity))
                stock.amount = max(F(0), min(stock.capacity, stock.amount))
        ledger.integrate(site, end - at, essential, F(str(config.mortality_per_day)))
        deficits.extend((v, r, ledger.rows["shortage"][r]-before[r]) for r in resources
                        if ledger.rows["shortage"][r] > before[r])
    weighted = lambda row: resource_total(ledger.rows[row],resources,scales)
    clip = lambda x: min(1., max(0., float(x)))
    survival = 1-ledger.deaths/ledger.admitted if ledger.admitted else 1.
    demand = weighted("requested")
    security = float(1-weighted("shortage")/demand) if demand else 1.
    cohort = {m.id: m for m, _ in context.mission_status if m.deadline <= end}
    cohort.update((m.id, m) for m in o.missions if m.id not in o.generated_missions and m.deadline <= end)
    total = sum(mission_weight(m) for m in cohort.values())
    success = float(sum(mission_weight(m) for m in cohort.values() if m.id in completed)/total) if total else 1.
    economy = sum(float(site.stock[r].production)*w for site in sites.values()
                  for r,w in scales.economic_weights.items() if r in site.stock)
    economy = clip((economy-context.initial_economy)/scales.economy)
    science = clip((sum(s.technology for s in sites.values())-context.initial_science)/scales.science)
    supplied = sum(bool(sites[v].model.startup_bundle) and
                   all(sites[v].received[r] >= q for r,q in sites[v].model.startup_bundle.items())
                   for v in context.discovered)
    expansion = supplied/len(context.discovered) if context.discovered else 0.
    _, score = score_formula(survival, security, economy, science, expansion, success,
        transport/scales.cost, weighted("waste")/F(str(scales.waste)), 1-success,
        risk/scales.risk, ledger.rows["consumed"].get("energy", 0)/F(str(scales.energy)))
    return HorizonValue(score, tuple(deficits), frozenset(completed))
