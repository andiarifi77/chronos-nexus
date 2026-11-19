"""Independent replay validator and pure reservation transactions for Phase 7."""

from collections import defaultdict, deque
from dataclasses import dataclass, replace
from fractions import Fraction as F
from math import ceil

from .output import Assignment
from .planning import validate_proposal
from .reservations import Reservation, Reservations
from .validation import check


def cancellation_closure(jobs, roots):
    by_id = {j.id:j for j in jobs}
    check(len(set(roots)) == len(roots) and set(roots) <= by_id.keys(), "only unstarted jobs can be replaced")
    children = defaultdict(list)
    for job in jobs:
        for parent in job.predecessors:
            children[parent].append(job.id)
    removed, queue = set(roots), deque(roots)
    while queue:
        for child in children[queue.popleft()]:
            if child not in removed:
                removed.add(child)
                queue.append(child)
    return frozenset(removed)


def released_observation(o, roots):
    removed = cancellation_closure(o.pending_jobs, roots)
    cancelled = {mid for j in o.pending_jobs if j.id in removed for mid in j.cargo_assignments}
    remaining = tuple(x for x in o.schedule_withdrawals if x[0] not in removed)
    schedule_missions = o.scheduled_mission_ids | {mid for j in o.pending_jobs for mid in j.cargo_assignments}
    promised = defaultdict(int)
    for _, v, r, q, _ in remaining: promised[v,r] += q
    for p in o.delivery_promises:
        if not p.loaded and p.mission_id not in schedule_missions and p.mission_id not in cancelled:
            promised[p.origin,p.resource] += p.amount
    raw = {(v,r):q for v,r,q in o.physical_inventory}
    restored = defaultdict(int)
    for owner,v,r,q,_ in o.schedule_withdrawals:
        if owner in removed: restored[v,r] += q
    locations = tuple(replace(v,resources={r:replace(i,stock=max(0,int(raw[v.id,r])-promised[v.id,r])
                                                    if (v.id,r) in raw else i.stock+restored[v.id,r])
                                           for r,i in v.resources.items()}) for v in o.locations)
    pending = tuple(j for j in o.pending_jobs if j.id not in removed)
    old_ships = {s for j in o.pending_jobs for s in j.spacecraft_ids}
    fixed = o.fixed_busy_ships | (o.busy_ships - old_ships)
    return replace(o,locations=locations,pending_jobs=pending,schedule_withdrawals=remaining,
                   busy_ships=fixed | {s for j in pending for s in j.spacecraft_ids},
                   assigned_missions=o.assigned_missions-cancelled,
                   delivery_promises=tuple(p for p in o.delivery_promises if p.mission_id not in cancelled),
                   route_reservations=tuple(r for r in o.route_reservations if r.owner not in removed)), removed


class StockBudget:
    """Conservative shared withdrawals: no credit for future production/delivery."""
    def __init__(self, observation):
        from .construction import rate_timeline
        self.now = observation.time
        self.inventory = {(v.id,r):i for v in observation.locations for r,i in v.resources.items()}
        self.rates = rate_timeline(observation)
        self.used, self.latest = defaultdict(int), defaultdict(lambda: self.now)
        # Amounts are already removed from available-to-promise inventory. Keep
        # their latest withdrawal time so a new early job cannot consume the
        # consumption buffer needed by a retained later commitment.
        for _,v,r,_,t in observation.schedule_withdrawals:
            self.latest[v,r] = max(self.latest[v,r],t)
        for p in observation.delivery_promises:
            if not p.loaded and p.mission_id not in observation.scheduled_mission_ids:
                self.latest[p.origin,p.resource] = max(self.latest[p.origin,p.resource],p.departure)

    def copy(self):
        clone = object.__new__(StockBudget)
        clone.now,clone.inventory,clone.rates = self.now,self.inventory,self.rates  # immutable records
        clone.used = defaultdict(int,self.used)
        clone.latest = defaultdict(lambda:clone.now,self.latest)
        return clone

    def take(self, site, resource, quantity, time):
        key = (site,resource)
        check(key in self.inventory and time >= self.now and quantity >= 0, "invalid stock withdrawal")
        inv = self.inventory[key]
        latest = max(self.latest[key],time)
        used = self.used[key] + quantity
        # Credit no production or deliveries; integrate known changes in demand.
        demand, at, consumption = F(0), self.now, inv.consumption.fraction
        for t, _, c in self.rates[key]:
            if t > latest: break
            demand += consumption * (t-at)
            at, consumption = t, c
        demand += consumption * (latest-at)
        check(inv.available and used + ceil(demand) <= inv.stock,
              "insufficient unreserved stock at scheduled loading/refueling")
        self.used[key],self.latest[key] = used,latest


def job_assignments(job, missions):
    load = next(s for s in job.steps if s.kind == "load")
    routes = tuple(s.route_id for s in job.steps if s.kind == "travel" and s.start >= load.end)
    return tuple(Assignment(mid,sid,load.start,job.end,routes,missions[mid].cargo_type,missions[mid].cargo_amount)
                 for mid,sid in job.cargo_assignments.items())


@dataclass
class ScheduleValidation:
    cancelled: frozenset
    reservations: tuple
    withdrawals: tuple
    ships: dict
    budget: StockBudget


def _receiving_check(o,plan,withdrawals,missions):
    """Nominal fixed-rate storage replay; existing overflows are not new actions."""
    events = defaultdict(list)
    from .construction import rate_timeline
    rates = rate_timeline(o)
    raw = {(v,r):q for v,r,q in o.physical_inventory}
    for _,v,r,q,t in (*o.schedule_withdrawals,*withdrawals):
        events[v,r].append((max(o.time,t),1,-q,False))
    for p in o.delivery_promises:
        if not p.loaded and p.mission_id not in o.scheduled_mission_ids:
            events[p.origin,p.resource].append((max(o.time,p.departure),1,-p.amount,False))
        if p.arrival is not None and p.arrival>=o.time:
            events[p.destination,p.resource].append((p.arrival,0,p.amount,False))
    for j in plan.jobs:
        for mid in j.cargo_assignments:
            m = missions[mid]
            events[m.destination,m.cargo_type].append((j.end,0,m.cargo_amount,True))
    for v in o.locations:
        for resource,inv in v.resources.items():
            quantity = F(raw.get((v.id,resource),inv.stock))
            time = o.time
            net = inv.production.fraction-(inv.consumption.fraction if inv.available else 0)
            changes = [(t, p-(c if inv.available else 0)) for t,p,c in rates[v.id,resource]]
            timeline = [(t, order, q, new, None) for t,order,q,new in events[v.id,resource]]
            timeline += [(t, -1, 0, False, net_rate) for t, net_rate in changes]
            for at,_,change,new,new_net in sorted(timeline):
                quantity = max(F(0),min(F(inv.capacity),quantity+net*(at-time)))
                if new: check(quantity+change<=inv.capacity,"scheduled delivery would overflow storage")
                quantity = max(F(0),min(F(inv.capacity),quantity+change))
                if new_net is not None: net = new_net
                time = at


def validate_schedule(observation, proposal):
    """Replay declared steps independently of the scheduler's route search."""
    p = proposal.plan
    p.validate()
    check(not p.assignments, "timed and legacy assignments cannot be mixed in one transaction")
    o, removed = released_observation(observation,p.cancel_jobs)
    plain = replace(proposal,plan=replace(p,jobs=(),cancel_jobs=()))
    validate_proposal(o,plain,o.route_reservations)
    missions = {m.id:m for m in (*o.missions,*p.transport_requests)}
    ships = {s.id:s for s in o.spacecraft}
    resources = {r.id:r for r in o.resources}
    routes = {e.id:e for e in o.routes}
    sites = {v.id:v for v in o.locations}
    fleets = {f.id:f for f in o.fleets if f.coordinated}
    facilities = {f.id:f for f in o.infrastructure}
    o = replace(o, building_facilities=(*o.building_facilities,
                    *((facilities[c.infrastructure_id], c.completion) for c in p.construction)))
    budget = StockBudget(o)
    immediate = []
    for c in p.construction:
        f = facilities[c.infrastructure_id]
        for r,q in f.materials.items():
            budget.take(f.location,r,q,o.time)
            immediate.append(("construction",f.location,r,q,o.time))
    unavailable = set(o.busy_ships)
    for r in proposal.refuels:
        budget.take(ships[r.spacecraft_id].location,"fuel",r.amount,o.time)
        immediate.append(("refuel",ships[r.spacecraft_id].location,"fuel",r.amount,o.time))
        unavailable.add(r.spacecraft_id)
    reservations, withdrawals, last = list(o.route_reservations), [], {}
    seen = set(o.assigned_missions)
    job_ids = {j.id for j in o.pending_jobs} | set(o.active_job_ids)
    for job in sorted(p.jobs,key=lambda j:(j.start,j.id)):
        check(job.id not in job_ids and job.id not in missions, "duplicate or ambiguous job ID")
        job_ids.add(job.id)
        check(all(s in ships and s not in unavailable for s in job.spacecraft_ids), "unavailable job member")
        members = [ships[s] for s in job.spacecraft_ids]
        if job.fleet_id is None:
            check(len(members)==1 and members[0].id not in o.coordinated_members,"coordinated member needs complete fleet")
        else:
            check(job.fleet_id in fleets and set(job.spacecraft_ids)==set(fleets[job.fleet_id].spacecraft_ids),
                  "fleet membership must be explicit and complete")
        check(set(job.cargo_assignments.values()) <= set(job.spacecraft_ids), "cargo assigned outside fleet")
        check(len(set(job.cargo_assignments.values()))==len(job.cargo_assignments), "one indivisible mission per member per operation")
        check(set(job.predecessors)=={last[s] for s in job.spacecraft_ids if s in last}, "missing or incorrect downstream dependency")
        check(len({s.location for s in members})==1,"fleet must start together")
        check(job.start >= max(o.time,*(s.availability_time for s in members)),"overlapping ship availability")
        tasks = []
        for mid,sid in job.cargo_assignments.items():
            check(mid in missions and mid not in seen,"unknown or repeated scheduled mission")
            m = missions[mid]
            check(set(m.required_capabilities) <= set(ships[sid].capabilities),"missing mission capability")
            tasks.append(m)
            seen.add(mid)
        check(len({(m.origin,m.destination) for m in tasks})==1,"fleet missions require common endpoints")
        cargo = {s.id:dict(s.cargo) for s in members}
        fuel = {s.id:s.current_fuel for s in members}
        position, time, loaded = members[0].location,job.start,False
        speed = min(F(str(s.speed)) for s in members)
        for step in job.steps:
            check(step.start >= time and step.location==position,"discontinuous schedule")
            if step.kind == "travel":
                check(step.route_id in routes,"unknown schedule route")
                e = routes[step.route_id]
                check(e.origin==position and e.available and e.reliability>0,"unavailable/disconnected route")
                check(step.end-step.start==max(1,ceil(F(e.travel_time)/speed)),"incorrect common travel time")
                volume = sum(max(1,sum(resources[r].cargo_volume*q for r,q in cargo[s.id].items())) for s in members)
                reservation = Reservation(job.id,e.id,step.start,step.end,volume)
                check(Reservations.fits(reservations,reservation,e.capacity),"shared route occupancy conflict")
                reservations.append(reservation)
                for s in members:
                    check(s.reliability>0 and fuel[s.id]>=e.fuel,"individual ship fuel/reliability infeasible")
                    fuel[s.id] -= e.fuel
                position = e.destination
            elif step.kind == "refuel":
                check(sites[position].refueling and step.end-step.start==o.refueling_minutes,"invalid refueling site/duration")
                check(bool(step.fuel) and set(step.fuel)<=set(job.spacecraft_ids),"invalid refuel member")
                for sid,q in step.fuel.items():
                    check(q>0 and fuel[sid]+q<=ships[sid].fuel_capacity,"individual fuel tank overflow")
                    budget.take(position,"fuel",q,step.start)
                    withdrawals.append((job.id,position,"fuel",q,step.start))
                    fuel[sid] += q
            else:
                check(not loaded and step.end-step.start==o.loading_minutes,"invalid/repeated loading")
                for m in tasks:
                    check(position==m.origin and step.start>=max(o.time,m.release_time),"loading before release or at wrong origin")
                    check(m.cargo_type in sites[m.destination].resources and m.cargo_amount<=sites[m.destination].resources[m.cargo_type].capacity,
                          "destination cannot hold indivisible cargo")
                    budget.take(position,m.cargo_type,m.cargo_amount,step.start)
                    withdrawals.append((job.id,position,m.cargo_type,m.cargo_amount,step.start))
                    sid = job.cargo_assignments[m.id]
                    cargo[sid][m.cargo_type] = cargo[sid].get(m.cargo_type,0)+m.cargo_amount
                    check(sum(resources[r].cargo_volume*q for r,q in cargo[sid].items())<=ships[sid].cargo_capacity,
                          "individual cargo overload")
                loaded = True
            time = step.end
        check(loaded and all(position==m.destination and time<=m.deadline for m in tasks),"wrong destination or missed deadline")
        for m in tasks:
            cargo[job.cargo_assignments[m.id]][m.cargo_type] -= m.cargo_amount
        for s in members:
            ships[s.id] = replace(s,location=position,availability_time=time,current_fuel=fuel[s.id],cargo=cargo[s.id])
            last[s.id] = job.id
    _receiving_check(o,p,(*withdrawals,*immediate),missions)
    return ScheduleValidation(removed,tuple(r for r in reservations if r.owner in {j.id for j in p.jobs}),
                              tuple(withdrawals),ships,budget)
