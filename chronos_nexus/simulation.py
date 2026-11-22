"""Event-driven reference simulator. World truth never crosses the observation API."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, replace
from fractions import Fraction as F
import heapq
from math import ceil
from time import perf_counter

from .accounting import Ledger, Site
from .models import Inventory, Rate
from .output import (Allocation, Assignment, Metric, MissionStatus, Plan, Replanning,
                     Result, METRIC_NAMES, RefuelingRecord)
from .planning import (BaselinePlanner, Observation, Proposal, Reservations,
                       duration, validate_proposal)
from .prediction import DeliveryPromise
from .validation import check, ValidationError
from .schedule_execution import ScheduleExecution
from .schedule_validation import validate_schedule


@dataclass
class Trip:
    assignment: Assignment
    leg: int = 0
    edge: object = None
    remaining: int = 0
    total: int = 0
    token: int = 0


class Simulator:
    def __init__(self, scenario, *, private_events=None, outcome_seed=0, replanning_mode="incremental"):
        scenario.validate()
        self._initialize(scenario, deepcopy(scenario.configuration), private_events, outcome_seed, replanning_mode, False)

    @classmethod
    def _from_input(cls, scenario, config, events, outcome_seed, replanning_mode):
        """Take ownership of a freshly decoded, validated scenario in the CLI worker."""
        sim = cls.__new__(cls)
        sim._initialize(scenario, config, events, outcome_seed, replanning_mode, True)
        return sim

    def _initialize(self, scenario, config, private_events, outcome_seed, replanning_mode, owned):
        self.config = config
        isolate = (lambda x: x) if owned else deepcopy
        self.region = None
        self._local_missions = {}
        self._settled = {}
        self.resources = {r.id: r for r in scenario.resources}
        check("fuel" in self.resources or not any(s.current_fuel or s.fuel_capacity for s in scenario.spacecraft),
              "fuel resource must be declared for spacecraft tanks")
        self.sites = {x.id: Site.create(x) for x in isolate(scenario.locations)}
        from .packed_routes import PackedRoutes
        compact = isinstance(scenario.routes, PackedRoutes)
        self.routes = scenario.routes if compact else {x.id: x for x in scenario.routes}
        self.ships = {x.id: isolate(x) for x in scenario.spacecraft}
        self.facilities = {x.id: isolate(x) for x in scenario.infrastructure}
        self.fleets = tuple(scenario.fleets)
        self.coordinated_members = frozenset(s for f in scenario.fleets if f.coordinated for s in f.spacecraft_ids)
        self._unreleased = {}
        self.missions, self.status, self.reasons = {}, {}, {}
        self.queue, self._serial = [], 0
        self.time, self.version = 0, 0
        from .uncertainty import OutcomeStreams
        self._outcomes = OutcomeStreams(outcome_seed)
        self.reservations = Reservations()
        self.pending, self.trips = {}, {}
        self.scheduling = ScheduleExecution(self)
        self.refueling = set()
        self.disabled, self.destroyed = set(), set()
        self.blocks = defaultdict(set)
        unavailable = self.routes.unavailable if compact else (e.id for e in self.routes.values() if not e.available)
        for edge_id in unavailable:
            self.blocks[("route",edge_id)].add("initially_unavailable")
        for site in self.sites.values():
            for r, stock in site.stock.items():
                if not stock.available: self.blocks[("resource",(site.model.id,r))].add("initially_unavailable")
        self.started, self.finished = set(), set()
        self.budget = self.config.construction_budget
        self.history, self.construction_history, self.replanning = [], [], []
        self.infrastructure_decisions = []
        self.build_due = defaultdict(list)
        self.refuel_history = []
        self.generated_missions = set()
        self.shortage_history, self.allocation_history = [], []
        self.audit = []
        self.rejected_plans = []
        self.effect_adjustments = []
        self.ledger = Ledger(self.resources)
        self.fuel_burned = 0
        self.distance = self.risk = self.operating_cost = 0.0
        self.events_handled = 0
        self.replan_seconds = []
        self._has_run = False
        from .replanning import RepairManager
        self.repair = RepairManager(self,replanning_mode)
        self._initial_economy = self._economy()
        self._initial_science = sum(v.technology for v in self.sites.values())
        self.discovered = set()
        for site in self.sites.values():
            self.ledger.admitted += site.population
            for r, stock in site.stock.items(): self.ledger.add("initial", r, stock.amount)
        for s in self.ships.values():
            for r, q in s.cargo.items(): self.ledger.add("initial", r, q)
            if s.current_fuel: self.ledger.add("initial", "fuel", s.current_fuel)
            self._push(s.availability_time, 1, s.id, "wake", None)
        for m in scenario.missions: self._schedule_mission(isolate(m))
        events = tuple(scenario.events if private_events is None else private_events)
        # Cross-record validation includes private definitions but never exposes them.
        if private_events is not None:
            if not owned:
                # Direct callers may supply mutable or malformed event definitions.
                replace(scenario, events=events)
            else:
                from .scenario import Scenario
                Scenario.validate_references(scenario, events)
        for e in events: self._push(e.time, 0, e.id, "external", isolate(e))
        self._push(0, 1, "", "wake", None)
        self._push(self.config.horizon, 1, "horizon", "wake", None)

    def _push(self, time, priority, key, kind, payload):
        self._serial += 1
        heapq.heappush(self.queue, (time, priority, key, self._serial, kind, payload))

    def _schedule_mission(self, m):
        self._unreleased[m.id] = m
        self._push(max(self.time, m.release_time), 1, m.id, "release", m.id)
        self._push(m.deadline, 2, m.id, "deadline", m.id)

    def _economy(self):
        return sum(float(v.stock[r].production) * w for v in self.sites.values()
                   for r, w in self.config.score_scales.economic_weights.items() if r in v.stock)

    def observation(self):
        self._settle_background()
        return self._view(None)

    def decision_view(self):
        return self._view(self.region)

    def _view(self, region):
        from .horizon import public_score
        sites = tuple(self.sites[v] for v in region.locations) if region else tuple(self.sites.values())
        edges = tuple(self.routes[k] for k in region.routes) if region else tuple(self.routes.values())
        ships = region.ships if region else self.ships
        facilities = region.facilities if region else self.facilities
        locations = []
        reserved = defaultdict(int)
        for a in self.pending.values(): reserved[a_origin(self, a), a.cargo_type] += a.cargo_amount
        for _,v,r,q,_ in self.scheduling.withdrawals(): reserved[v,r] += q
        for site in sites:
            inventory = {}
            for r, x in site.stock.items():
                consumption = max(F(0), x.per_person * site.population + x.fixed_consumption)
                inventory[r] = Inventory(max(0, int(x.amount) - reserved[site.model.id, r]), x.capacity,
                                         Rate(x.production.numerator, x.production.denominator),
                                         Rate(consumption.numerator, consumption.denominator), x.available)
            locations.append(replace(site.model, population=site.population, resources=inventory,
                                     technology=site.technology, defense=site.defense, refueling=site.refueling,
                                     strategic_importance=site.strategic_importance,
                                     startup_bundle=dict(site.model.startup_bundle)))
        busy = frozenset(self.destroyed | self.disabled | self.refueling | set(self.trips) |
                         {a.spacecraft_id for a in self.pending.values()})
        fixed_busy = busy | self.scheduling.active_ships()
        busy |= self.scheduling.busy()
        mission_ids = self._local_missions if region else self.missions
        available_missions = tuple(self.missions[mid] for mid in mission_ids
                                   if self.status[mid] in ("pending", "scheduled", "in_progress"))
        occupancy = defaultdict(int)
        for sid, trip in self.trips.items():
            if trip.edge is not None:
                occupancy[trip.edge.id] += self._volume(sid)
        for r in self.scheduling.active.values():
            if r.edge is not None:
                occupancy[r.edge.id] += sum(self._volume(s) for s in self.scheduling.members(r))
        # Fresh locations already own every nested mapping. Route/resource/mission/
        # fleet records contain only frozen records, scalars and immutable tuples.
        # Reuse those proven detached/immutable values; deepcopy every other field,
        # including cargo, facility effects, schedule fuel and score configuration.
        memo = {id(x):x for group in (locations,edges,self.resources.values(),
                                     available_missions,self.fleets) for x in group}
        return deepcopy(Observation(self.time, self.version, tuple(locations), edges,
                                    tuple(self.resources.values()), tuple(self.ships[k] for k in ships if k not in self.destroyed),
                                    available_missions, tuple(self.facilities[k] for k in facilities), busy,
                                    frozenset(m for m in mission_ids if self.status[m] != "pending"),
                                    frozenset(self.started), self.budget, self.config.refueling_minutes,
                                    self.coordinated_members,
                                    tuple(self.pending.values()) + tuple(t.assignment for t in self.trips.values()),
                                    self._observed_reservations(),
                                    tuple((v.model.id,r,x.amount) for v in sites for r,x in v.stock.items()),
                                    tuple(DeliveryPromise(a.mission_id, self.missions[a.mission_id].origin,
                                                          self.missions[a.mission_id].destination, a.cargo_type,
                                                          a.cargo_amount, a.departure,
                                                          self._promise_eta(a,loaded), loaded)
                                          for a,loaded in [(a,False) for a in self.pending.values()]
                                          + [(t.assignment,True) for t in self.trips.values()]) + self.scheduling.promises(),
                                    tuple(occupancy.items()),
                                    self.config.horizon, self.config.planning_horizon, frozenset(self.generated_missions),
                                    self.fleets,self.config.loading_minutes,
                                    tuple(j for j,_ in self.scheduling.pending.values()),frozenset(self.scheduling.active),
                                    self.scheduling.withdrawals(),fixed_busy,
                                    frozenset(p.mission_id for p in self.scheduling.promises()),
                                    tuple((self.facilities[c.infrastructure_id], c.completion)
                                          for c in self.construction_history if c.infrastructure_id not in self.finished),
                                    tuple((v.model.id, r, x.per_person, x.fixed_consumption)
                                          for v in sites for r, x in v.stock.items()),
                                    tuple(self.config.score_scales.resource_units.items()),
                                    tuple((r.job,r.index,r.in_step,r.loaded) for r in self.scheduling.active.values()
                                          if r.index<len(r.job.steps)),
                                    frozenset(self.disabled | self.destroyed | self.refueling),
                                    self.repair.public_changes,self.repair.reconsider,None if region else public_score(self)),memo)

    def _promise_eta(self, assignment, loaded):
        """Nominal ETA becomes unknown after observable delay or a future block."""
        if assignment.arrival<self.time or assignment.spacecraft_id in self.disabled: return None
        first = 0
        if loaded:
            trip = self.trips[assignment.spacecraft_id]
            first = trip.leg + int(trip.edge is not None)
            boundary = assignment.departure + sum(duration(self.routes[e],self.ships[assignment.spacecraft_id])
                                                    for e in assignment.route_ids[:first])
            if (self.time>=boundary if trip.edge is not None else self.time>boundary): return None
        if any(not self.routes[e].available for e in assignment.route_ids[first:]): return None
        return assignment.arrival

    def _observed_reservations(self):
        """Unknown occupied-until times block new entries until observed release."""
        from .reservations import Reservation
        entries = list(self.reservations.entries)
        guards = []
        for r in self.scheduling.active.values():
            if r.edge is not None and (set(r.job.spacecraft_ids)&self.disabled or self.time>=r.job.steps[r.index].end):
                guards.append((r.job.id,r.edge.id,sum(self._volume(s) for s in self.scheduling.members(r))))
        for sid,t in self.trips.items():
            nominal = t.assignment.departure + sum(duration(self.routes[e],self.ships[sid])
                                                    for e in t.assignment.route_ids[:t.leg+1])
            if t.edge is not None and (sid in self.disabled or self.time>=nominal):
                guards.append((t.assignment.mission_id,t.edge.id,self._volume(sid)))
        for owner,edge,volume in guards:
            entries = [r for r in entries if (r.owner,r.edge)!=(owner,edge)]
            entries.append(Reservation(owner,edge,self.time,max(self.time+1,self.config.horizon+1),volume))
        return tuple(entries)

    def submit(self, proposal):
        """Atomic preflight then commit. Future execution still rechecks physical truth."""
        schedule = None
        if proposal.plan.jobs or proposal.plan.cancel_jobs:
            if self.region:
                for job in proposal.plan.jobs:
                    check(job.id not in self.missions, "duplicate or ambiguous job ID")
            schedule = validate_schedule(self.decision_view(),proposal)
            additions = ()
        else:
            observed = self.decision_view()
            additions = validate_proposal(observed, proposal, observed.route_reservations)
        for m in proposal.plan.transport_requests:
            check(m.id not in self.missions and m.id not in self._unreleased, "transport request ID already exists")
        for m in proposal.plan.transport_requests:
            self.missions[m.id], self.status[m.id] = m, "pending"
            self.generated_missions.add(m.id)
            if self.region:
                self._local_missions[m.id] = None
            self._push(m.deadline, 2, m.id, "deadline", m.id)
        self.shortage_history.extend(proposal.plan.predicted_shortages)
        self.allocation_history.extend(proposal.plan.allocation_demands)
        self.infrastructure_decisions.extend(proposal.plan.infrastructure_decisions)
        self.reservations.entries.extend(additions)
        if schedule is not None: self.scheduling.commit(proposal.plan,schedule)
        for a in proposal.plan.assignments:
            self.pending[a.mission_id] = a
            self.status[a.mission_id] = "scheduled"
            self.history.append(a)
            self._push(a.departure, 5, a.mission_id, "depart", a.mission_id)
            self.repair.track_legacy(a)
        for item in proposal.plan.construction:
            f = self.facilities[item.infrastructure_id]
            self.budget -= f.construction_cost
            self.started.add(f.id)
            for r, q in f.materials.items():
                self.sites[f.location].stock[r].amount -= q
                self.ledger.add("materials", r, q)
            self.construction_history.append(item)
            self.build_due[item.completion].append(f.id)
            self._push(item.completion, 1, f.id, "build", f.id)
            self.repair.track_build(f)
        for item in proposal.refuels:
            s = self.ships[item.spacecraft_id]
            self.sites[s.location].stock["fuel"].amount -= item.amount
            self.ships[s.id] = replace(s, current_fuel=s.current_fuel + item.amount,
                                       availability_time=self.time + self.config.refueling_minutes)
            self.refueling.add(s.id)
            self.refuel_history.append(RefuelingRecord(s.id,s.location,self.time,
                                                       self.time+self.config.refueling_minutes,item.amount))
            self._push(self.time + self.config.refueling_minutes, 1, s.id, "refueled", s.id)
            self.audit.append((self.time, "refuel", s.id))
        if proposal.plan.assignments or proposal.plan.construction or proposal.refuels or proposal.plan.transport_requests or schedule is not None:
            self.version += 1
        self.repair.accepted(proposal)

    def cancel(self, mission_id, reason="cancelled by planner"):
        if self.scheduling.cancel_mission(mission_id,reason):
            self.status[mission_id] = "cancelled"
            return
        check(mission_id in self.pending, "only unstarted missions can be cancelled")
        self.pending.pop(mission_id)
        self.reservations.release(mission_id)
        self.repair.remove("legacy",mission_id)
        self.status[mission_id] = "cancelled"
        self.reasons[mission_id] = reason
        self.version += 1

    def _invalidate(self, mid, reason):
        if mid in self.pending: self.repair.statistics["invalidated_legacy"] += 1
        self.pending.pop(mid, None)
        self.reservations.release(mid)
        self.repair.remove("legacy",mid)
        if self.status.get(mid) not in ("failed", "cancelled"):
            self.status[mid] = "pending"
        self.reasons[mid] = reason
        self.audit.append((self.time, "invalidated", mid))

    def _used(self, edge_id):
        return self.scheduling.occupancy(edge_id) + sum(self._volume(sid) for sid, trip in self.trips.items()
                   if trip.edge is not None and trip.edge.id == edge_id)

    def _volume(self, sid):
        return max(1, sum(self.resources[r].cargo_volume * q for r, q in self.ships[sid].cargo.items()))

    def _depart(self, mid):
        a = self.pending.get(mid)
        if a is None or a.departure != self.time: return
        s, m = self.ships[a.spacecraft_id], self.missions[mid]
        stock = self.sites[m.origin].stock[m.cargo_type]
        reason = None
        if s.id in self.destroyed | self.disabled or s.location != m.origin or s.availability_time > self.time:
            reason = "ship unavailable at departure"
        elif self.status[mid] == "failed" or self.time > m.deadline:
            reason = "mission expired"
        elif not stock.available or stock.amount < m.cargo_amount:
            reason = "reserved inventory no longer available"
        elif any(not self.routes[e].available for e in a.route_ids) or sum(self.routes[e].fuel for e in a.route_ids) > s.current_fuel:
            reason = "route changed"
        elif a.route_ids and self._used(a.route_ids[0]) + sum(self.resources[r].cargo_volume*q for r,q in s.cargo.items()) + m.cargo_amount * self.resources[m.cargo_type].cargo_volume > self.routes[a.route_ids[0]].capacity:
            reason = "actual route occupancy blocks departure"
        if reason:
            self._invalidate(mid, reason)
            return
        self.pending.pop(mid)
        stock.amount -= m.cargo_amount
        cargo = dict(s.cargo)
        cargo[m.cargo_type] = cargo.get(m.cargo_type, 0) + m.cargo_amount
        self.ships[s.id] = replace(s, cargo=cargo)
        self.trips[s.id] = Trip(a)
        self.status[mid] = "in_progress"
        self.audit.append((self.time, "departure", mid))
        self._enter(s.id)

    def _enter(self, sid):
        trip, ship = self.trips[sid], self.ships[sid]
        if trip.leg == len(trip.assignment.route_ids):
            self._deliver(sid)
            return
        if sid in self.disabled: return
        edge = self.routes[trip.assignment.route_ids[trip.leg]]
        if not edge.available or edge.reliability == 0 or ship.current_fuel < edge.fuel or self._used(edge.id) + self._volume(sid) > edge.capacity:
            return  # waiting at a node; retry only at subsequent known event batches
        self.ships[sid] = replace(ship, current_fuel=ship.current_fuel - edge.fuel)
        self.fuel_burned += edge.fuel
        if edge.fuel: self.ledger.add("consumed", "fuel", edge.fuel)
        travel, alive, reason = self._outcomes.traversal(edge, ship)
        trip.total = trip.remaining = travel
        trip.edge = edge
        trip.token += 1
        if not alive:
            self._destroy(sid, reason)
            return
        self._push(self.time + trip.remaining, 1, sid, "arrive", (sid, trip.token))
        nominal = trip.assignment.departure + sum(duration(self.routes[e],ship)
                                                  for e in trip.assignment.route_ids[:trip.leg+1])
        if nominal>self.time: self._push(nominal, 1, sid, "nominal_legacy", (sid,trip.token))
        self.audit.append((self.time, "entry", edge.id, sid, self._used(edge.id)))

    def _arrive(self, sid, token):
        trip = self.trips.get(sid)
        if trip is None or trip.token != token or sid in self.disabled: return
        self.ships[sid] = replace(self.ships[sid], location=trip.edge.destination)
        trip.edge = None
        trip.leg += 1
        # Continuation enters only after all same-time external changes and arrivals.
        if trip.leg == len(trip.assignment.route_ids): self._deliver(sid)

    def _deliver(self, sid):
        trip = self.trips.pop(sid)
        a, ship = trip.assignment, self.ships[sid]
        m = self.missions[a.mission_id]
        stock = self.sites[m.destination].stock[m.cargo_type]
        accepted = min(a.cargo_amount, int(stock.capacity - stock.amount))
        stock.amount += accepted
        self.sites[m.destination].received[m.cargo_type] += accepted
        self.ledger.add("delivered", m.cargo_type, accepted)
        self.ledger.add("waste", m.cargo_type, a.cargo_amount - accepted)
        cargo = dict(ship.cargo)
        cargo[m.cargo_type] -= a.cargo_amount
        self.ships[sid] = replace(ship, cargo={r:q for r,q in cargo.items() if q}, availability_time=self.time)
        if self.status[m.id] != "failed":
            self.status[m.id] = "completed" if self.time <= m.deadline and accepted == m.cargo_amount else "failed"
        self.reasons[m.id] = "delivered" if self.status[m.id] == "completed" else "late or insufficient accepted delivery"
        self.reservations.release(m.id)
        self.repair.remove("legacy",m.id)
        self.repair.note(f"delivery:{m.id}:{self.time}","delivery",
                         (("ship",sid),("inventory",(m.destination,m.cargo_type))),opportunity=True,global_opportunity=True)
        self.audit.append((self.time, "delivery", m.id, accepted))

    def _destroy(self, sid, reason):
        if sid in self.destroyed: return
        s = self.ships[sid]
        self.destroyed.add(sid)
        for r,q in s.cargo.items(): self.ledger.add("lost", r, q)
        if s.current_fuel: self.ledger.add("lost", "fuel", s.current_fuel)
        self.ships[sid] = replace(s, cargo={}, current_fuel=0)
        self.scheduling.destroyed(sid,s)
        trip = self.trips.pop(sid, None)
        if trip:
            mid = trip.assignment.mission_id
            self.status[mid], self.reasons[mid] = "failed", reason
            self.reservations.release(mid)
            self.repair.remove("legacy",mid)
        for kind,mid in self.repair.index.affected((("ship",sid),)):
            if kind=="legacy" and mid in self.pending: self._invalidate(mid, reason)

    def _integrate(self, until):
        elapsed = until - self.time
        self.scheduling.integrate(elapsed)
        essential = {r for r,x in self.resources.items() if x.essential}
        active_sites = self.sites if self.region is None else self.region.locations
        mortality = F(str(self.config.mortality_per_day))
        for site_id in active_sites:
            site = self.sites[site_id]
            before = {r:x.amount for r,x in site.stock.items()}
            population = site.population
            self.ledger.integrate(site, elapsed, essential, mortality)
            keys = [("inventory",(site.model.id,r)) for r,x in site.stock.items() if int(x.amount)>int(before[r])]
            if population!=site.population: keys.append(("location",site.model.id))
            if keys:
                self.repair.note(f"inventory:{site.model.id}:{until}","inventory_growth",keys,
                                 opportunity=True,global_opportunity=True)
        for sid, trip in self.trips.items():
            if trip.edge is not None:
                self.operating_cost += elapsed * self.ships[sid].operating_cost
                self.risk += elapsed * trip.edge.risk
                if sid not in self.disabled:
                    active = min(elapsed, trip.remaining)
                    self.distance += trip.edge.distance * active / trip.total
                    trip.remaining -= active
        self.time = until
        self.version += 1

    def _settle(self, site_id):
        if self.region is None or site_id in self.region.location_ids:
            return
        previous = self._settled.get(site_id, 0)
        if previous != self.time:
            essential = {r for r, resource in self.resources.items() if resource.essential}
            self.ledger.integrate(self.sites[site_id], self.time - previous, essential,
                                  F(str(self.config.mortality_per_day)))
        self._settled[site_id] = self.time

    def _settle_background(self):
        if self.region is not None:
            for site_id in self.sites:
                self._settle(site_id)

    def _complete_build(self, fid):
        if fid in self.finished: return
        from .construction import apply_effects
        batches = defaultdict(list)
        for identifier in self.build_due.pop(self.time, ()):
            f = self.facilities[identifier]
            batches[f.location].append(f)
        for location, facilities in batches.items():
            for r in apply_effects(self.sites[location], facilities):
                self.effect_adjustments.append(f"t={self.time}: construction rate for {location}/{r} clamped at zero after world changes")
            for f in facilities:
                self.ledger.admitted += f.population_impact
                self.finished.add(f.id)
                self.audit.append((self.time, "construction_complete", f.id))
                self.repair.remove("build",f.id)
            self.repair.note(f"construction:{location}:{self.time}","construction_complete",
                             (("location",location),),opportunity=True,global_opportunity=True)

    def _external(self, e):
        self.events_handled += 1
        if e.kind in ("population_increase", "production_decrease", "resource_unavailable"):
            self._settle(e.target)
        if e.kind in ("route_unavailable","pirate_blockade","wormhole_collapse","route_danger_increase"):
            keys = (("route",e.target),("occupancy",e.target))
        elif e.kind in ("spacecraft_destroyed","mechanical_failure"):
            keys = [("ship",e.target)]
            keys.extend(("occupancy",r.edge.id) for r in self.scheduling.active.values()
                        if e.target in r.job.spacecraft_ids and r.edge is not None)
            if e.target in self.trips and self.trips[e.target].edge is not None:
                keys.append(("occupancy",self.trips[e.target].edge.id))
        elif e.resource is not None: keys = (("inventory",(e.target,e.resource)),)
        else: keys = (("location",e.target),)
        self.repair.note(e.id,e.kind,keys,opportunity=e.kind in ("route_danger_increase","new_colony"),
                         global_opportunity=e.kind=="new_colony")
        if e.kind in ("route_unavailable", "pirate_blockade", "wormhole_collapse"):
            self.blocks[("route", e.target)].add(e.id)
            self.routes[e.target] = replace(self.routes[e.target], available=False)
            if e.recovery_time: self._push(e.recovery_time, 0, e.id, "recover", ("route", e.target, e.id))
        elif e.kind == "route_danger_increase":
            self.routes[e.target] = replace(self.routes[e.target], risk=e.severity)
        elif e.kind == "spacecraft_destroyed": self._destroy(e.target, "destroyed by event")
        elif e.kind == "mechanical_failure":
            self.blocks[("ship", e.target)].add(e.id)
            self.disabled.add(e.target)
            self.scheduling.pause(e.target)
            if e.target in self.trips: self.trips[e.target].token += 1
            if e.recovery_time: self._push(e.recovery_time, 0, e.id, "recover", ("ship", e.target, e.id))
        elif e.kind == "production_decrease":
            self.sites[e.target].stock[e.resource].production *= 1 - F(str(e.severity))
        elif e.kind == "population_increase":
            self.sites[e.target].population += e.population_delta
            self.ledger.admitted += e.population_delta
        elif e.kind == "resource_unavailable":
            key = ("resource", (e.target, e.resource))
            self.blocks[key].add(e.id)
            self.sites[e.target].stock[e.resource].available = False
            if e.recovery_time: self._push(e.recovery_time, 0, e.id, "recover", (*key, e.id))
        elif e.kind == "new_colony":
            self._settled[e.target] = self.time
            self.sites[e.target] = Site.create(e.colony)
            self.discovered.add(e.target)
            self.ledger.admitted += e.colony.population
            for r,x in self.sites[e.target].stock.items(): self.ledger.add("introduced", r, x.amount)
            for route in e.routes: self.routes[route.id] = route
        elif e.mission is not None: self._schedule_mission(e.mission)
        self.audit.append((self.time, "external", e.id))

    def _recover(self, kind, target, eid):
        blocks = self.blocks[(kind,target)]
        blocks.discard(eid)
        if blocks: return
        if kind == "route": self.routes[target] = replace(self.routes[target], available=True)
        elif kind == "resource":
            self._settle(target[0])
            self.sites[target[0]].stock[target[1]].available = True
        else:
            self.disabled.discard(target)
            self.scheduling.recover(target)
            trip = self.trips.get(target)
            if trip and trip.edge is not None:
                trip.token += 1
                self._push(self.time + trip.remaining, 1, target, "arrive", (target,trip.token))
        key = ("inventory",target) if kind=="resource" else (kind,target)
        self.repair.note(f"recovery:{eid}:{self.time}","recovery",(key,),opportunity=True,
                         global_opportunity=kind in ("route","resource"))

    def _handle(self, kind, payload):
        if kind == "external": self._external(payload)
        elif kind == "recover": self._recover(*payload)
        elif kind == "release":
            m = self._unreleased.pop(payload)
            self.missions[m.id], self.status[m.id] = m, "pending"
            if self.region and (m.origin not in self.region.location_ids or m.destination not in self.region.location_ids):
                # The mission remains revealed, expires normally and contributes to the global score.
                # It cannot be assigned by this policy or displace a committed regional job.
                return
            if self.region:
                self._local_missions[m.id] = None
            self.repair.note(f"release:{m.id}:{self.time}","mission_release",
                             (("location",m.origin),("location",m.destination)),
                             opportunity=True,global_opportunity=True)
        elif kind == "arrive": self._arrive(*payload)
        elif kind == "build": self._complete_build(payload)
        elif kind == "refueled": self.refueling.discard(payload)
        elif kind == "deadline":
            if self.status.get(payload) != "completed":
                self.status[payload], self.reasons[payload] = "failed", "deadline expired"
                if payload in self.pending: self._invalidate(payload, "deadline expired")
                self.scheduling.cancel_mission(payload,"deadline expired")
        elif kind == "depart": self._depart(payload)
        elif kind == "job_start": self.scheduling.start(payload)
        elif kind == "job_done": self.scheduling.complete_step(payload)
        elif kind == "job_resume":
            if self.scheduling.live(kind,payload): self.scheduling.begin(self.scheduling.active[payload[0]])

    def run(self, planner=None, *, control=None, checkpoint=None):
        from .runtime import RunGuard, RunLimit
        check(not self._has_run, "simulator instances can run only once")
        self._has_run = True
        start = perf_counter()
        planner = BaselinePlanner(allocation=True) if planner is None else planner
        if control is None and hasattr(planner,"bind_run"):
            control = RunGuard(self.config.budget.run_seconds,self.config.budget.memory_bytes,
                               self.config.budget.output_reserve_fraction,start=start)
        if hasattr(planner,"bind_run"): planner.bind_run(control)
        from .control import AdaptivePlanner
        if isinstance(planner, AdaptivePlanner) and planner.use_region(len(self.sites), self.config.budget):
            from .region import Region
            self.region = Region.choose(self)
            planner.control_statistics.update(regional_sites=len(self.region.locations), world_sites=len(self.sites),
                                              regional_routes=len(self.region.routes), world_routes=len(self.routes))
        limited = ""
        self.repair.mode = getattr(planner,"replanning_mode",self.repair.mode)
        self.repair.opportunity_limit = getattr(planner,"opportunity_limit",self.repair.opportunity_limit)
        if getattr(planner, "allocation", False):
            interval = min(self.config.planning_horizon,
                           getattr(planner.allocation_policy, "horizon", self.config.planning_horizon))
            # A single rolling public wakeup keeps a quiet galaxy proactive.
            if self.time + interval < self.config.horizon:
                self._push(self.time + interval, 1, "forecast", "forecast", interval)
        if checkpoint is not None:
            try: checkpoint(self,planner)
            except RunLimit as exc: limited = str(exc)
        while self.queue and not limited:
            if control is not None:
                try: control.check("simulation")
                except RunLimit as exc:
                    limited = str(exc)
                    break
            # Cancelled private arrival times must not trigger observable planner calls.
            while self.queue and not self._live(self.queue[0]): heapq.heappop(self.queue)
            if not self.queue or self.queue[0][0] > self.config.horizon: break
            time = self.queue[0][0]
            self._integrate(time)
            while self.queue and self.queue[0][0] == time and self.queue[0][1] < 5:
                _, _, _, _, kind, payload = heapq.heappop(self.queue)
                self._handle(kind,payload)
                if kind == "forecast" and time + payload < self.config.horizon:
                    self._push(time + payload, 1, "forecast", "forecast", payload)
            if time < self.config.horizon:
                self.scheduling.retry()
                for sid in sorted(tuple(self.trips)):
                    if self.trips[sid].edge is None: self._enter(sid)
                begin = perf_counter()
                self.repair.process()
                proposal = planner(self.decision_view())
                try:
                    self.submit(proposal)
                except ValidationError as exc:
                    self.rejected_plans.append((time, str(exc)))
                self.replan_seconds.append(perf_counter() - begin)
                while self.queue and self.queue[0][0] == time:
                    _, _, _, _, kind, payload = heapq.heappop(self.queue)
                    self._handle(kind,payload)
            else:
                self.repair.process()
                break
            if checkpoint is not None:
                try: checkpoint(self,planner)
                except RunLimit as exc: limited = str(exc)
        self.assert_conservation()
        result = self.result(perf_counter() - start, planner)
        if control is not None:
            result = control.annotate(result,"resource_limit" if limited else None)
            result = replace(result,runtime_statistics=dict(result.runtime_statistics,
                observed_simulation_time=self.time,requested_horizon=self.config.horizon))
        if limited:
            result = replace(result,diagnostics=(*result.diagnostics,
                f"Stopped at a consistent simulation boundary ({limited}); score covers only minute {self.time}."))
        return result

    def _live(self, event):
        time, _, _, _, kind, payload = event
        if kind in ("job_start","job_done","job_resume"):
            return self.scheduling.live(kind,payload)
        if kind=="nominal_job":
            jid,generation,index = payload
            r = self.scheduling.active.get(jid)
            return r is not None and r.generation==generation and r.index==index
        if kind=="nominal_legacy":
            sid,token = payload
            return sid in self.trips and self.trips[sid].token==token and self.trips[sid].edge is not None
        if kind == "arrive":
            sid,token = payload
            return sid in self.trips and self.trips[sid].token == token and sid not in self.disabled
        if kind == "depart":
            return payload in self.pending and self.pending[payload].departure == time
        return True

    def assert_conservation(self):
        self._settle_background()
        for r in self.resources:
            actual = sum(site.stock[r].amount for site in self.sites.values() if r in site.stock)
            actual += sum(s.cargo.get(r,0) for s in self.ships.values())
            if r == "fuel": actual += sum(s.current_fuel for s in self.ships.values())
            rows = self.ledger.rows
            expected = sum(rows[k][r] for k in ("initial", "introduced", "produced"))
            expected -= sum(rows[k][r] for k in ("consumed", "materials", "lost", "waste"))
            check(actual == expected, f"resource conservation failed: {r}: {actual} != {expected}")
        for site in self.sites.values():
            check(site.population >= 0, "negative population")
            for stock in site.stock.values(): check(0 <= stock.amount <= stock.capacity, "inventory outside limits")

    def result(self, elapsed, planner):
        self._settle_background()
        from .simulation_metrics import make_result
        return make_result(self, elapsed, planner)


def a_origin(sim, assignment):
    return sim.missions[assignment.mission_id].origin
