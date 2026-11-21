"""Replay existing promises using only public observed state, never sampled ETAs."""

from collections import defaultdict
from dataclasses import replace

from .output import Plan
from .planning import Proposal, validate_proposal
from .schedule_validation import released_observation, validate_schedule
from .validation import check


def validate_legacy(o, assignment):
    """Detach just this promise, then independently preflight it again."""
    mid, sid = assignment.mission_id, assignment.spacecraft_id
    promises = tuple(p for p in o.delivery_promises if p.mission_id != mid)
    held = defaultdict(int)
    for _,v,r,q,_ in o.schedule_withdrawals: held[v,r] += q
    for p in promises:
        if not p.loaded and p.mission_id not in o.scheduled_mission_ids: held[p.origin,p.resource] += p.amount
    raw = {(v,r):q for v,r,q in o.physical_inventory}
    locations = tuple(replace(v, resources={r:replace(i,stock=max(0,int(raw.get((v.id,r),i.stock))-held[v.id,r]))
                                           for r,i in v.resources.items()}) for v in o.locations)
    view = replace(o, locations=locations, delivery_promises=promises,
                   busy_ships=(o.busy_ships-{sid}) | o.unavailable_ships,
                   assigned_missions=o.assigned_missions-{mid},
                   route_reservations=tuple(r for r in o.route_reservations if r.owner!=mid))
    validate_proposal(view, Proposal(Plan(o.version,o.time,(assignment,))), view.route_reservations)


def _terminal(o, active, ships, routes, missions):
    job, index, in_step, loaded = active
    members = set(job.spacecraft_ids)
    check(set(job.cargo_assignments)<=missions.keys(), "active predecessor mission expired")
    check(not members & o.unavailable_ships and members <= ships.keys(), "active predecessor unavailable")
    step = job.steps[index]
    check(o.time < step.end if in_step else o.time <= step.start, "active predecessor observably delayed")
    sites = {v.id:v for v in o.locations}
    for sid in members:
        ship = ships[sid]
        fuel, position = ship.current_fuel, ship.location
        for n,s in enumerate(job.steps[index:],index):
            if s.kind == "travel":
                e = routes[s.route_id]
                if not (n==index and in_step):
                    check(e.available and e.reliability>0, "active predecessor future route blocked")
                    fuel -= e.fuel
                    check(fuel>=0, "active predecessor fuel invalid")
                position = e.destination
            elif not (n==index and in_step):
                if s.kind=="refuel":
                    check(sites[s.location].resources["fuel"].available, "active predecessor fuel unavailable")
                    fuel += s.fuel.get(sid,0)
                else:
                    check(all(sites[s.location].resources[missions[m].cargo_type].available
                              for m in job.cargo_assignments), "active predecessor cargo unavailable")
        cargo = dict(ship.cargo)
        if loaded:
            for mid,member in job.cargo_assignments.items():
                if member==sid:
                    m = missions[mid]
                    cargo[m.cargo_type] = cargo.get(m.cargo_type,0)-m.cargo_amount
        ships[sid] = replace(ship,location=position,current_fuel=fuel,
                             cargo={r:q for r,q in cargo.items() if q},availability_time=job.end)


def validate_retained_job(o, identifier):
    """Validate this job and its pending ancestor prefix, preserving other holds.

    Descendant holds in that component are detached during replay; each affected
    descendant is checked separately. Active ancestors use nominal terminal
    states only while their public progress still supports the nominal times.
    """
    pending = {j.id:j for j in o.pending_jobs}
    active = {row[0].id:row for row in o.active_progress}
    replay, predecessors, todo = set(), set(), [identifier]
    while todo:
        jid = todo.pop()
        if jid in replay or jid in predecessors: continue
        if jid in active:
            predecessors.add(jid)
        elif jid in pending:
            replay.add(jid)
            todo.extend(pending[jid].predecessors)
    view, _ = released_observation(o, tuple(sorted(replay)))
    ships, routes, missions = ({s.id:s for s in view.spacecraft}, {e.id:e for e in view.routes},
                              {m.id:m for m in view.missions})
    freed = set()
    for jid in predecessors:
        _terminal(o, active[jid], ships, routes, missions)
        freed.update(active[jid][0].spacecraft_ids)
    view = replace(view, spacecraft=tuple(ships.values()), busy_ships=view.busy_ships-freed,
                   fixed_busy_ships=view.fixed_busy_ships-freed)
    jobs = tuple(replace(pending[jid],predecessors=tuple(p for p in pending[jid].predecessors if p in replay))
                 for jid in sorted(replay,key=lambda jid:(pending[jid].start,jid)))
    validate_schedule(view, Proposal(Plan(o.version,o.time,jobs=jobs)))


def retain_equivalent(observation, jobs, cancelled):
    """Preserve unchanged entire dependency components, including their IDs.

    New descendants prevent preservation: they must be validated/replaced with
    the whole chain, since the operational scheduler does not append to fixed work.
    """
    old = {j.id:j for j in observation.pending_jobs if j.id in cancelled}
    signature = lambda j: (j.spacecraft_ids,tuple(sorted(j.cargo_assignments.items())),j.fleet_id)
    new = {signature(j):j for j in jobs}
    adjacent = defaultdict(set)
    for j in old.values():
        for p in j.predecessors:
            if p in old: adjacent[j.id].add(p); adjacent[p].add(j.id)
    preserve, discard, visited = set(),set(),set()
    for root in old:
        if root in visited: continue
        component, queue = set(),[root]
        while queue:
            jid = queue.pop()
            if jid in component: continue
            component.add(jid); queue.extend(adjacent[jid])
        visited.update(component)
        matches = {jid:new.get(signature(old[jid])) for jid in component}
        if any(j is None or j.steps!=old[jid].steps for jid,j in matches.items()): continue
        ids = {j.id for j in matches.values()}
        if any(set(j.predecessors)&ids for j in jobs if j.id not in ids): continue
        inverse = {j.id:jid for jid,j in matches.items()}
        if any({inverse.get(p,p) for p in j.predecessors}!=set(old[jid].predecessors) for jid,j in matches.items()): continue
        preserve.update(component); discard.update(ids)
    return tuple(j for j in jobs if j.id not in discard),tuple(j for j in cancelled if j not in preserve)
