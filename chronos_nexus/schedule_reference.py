"""Independent exhaustive nominal scheduler for explicitly tiny test instances.

This enumerates integer waits, walks, refuel amounts, loading, mission orders and
ship assignments. It does not call the greedy search or operational validator.
"""

from dataclasses import dataclass, replace
from fractions import Fraction as F
from math import ceil

from .output import ScheduleStep, ScheduledJob
from .validation import check


@dataclass(frozen=True)
class ReferenceSchedule:
    jobs: tuple
    value: F
    complete: bool
    states: int


def exact_schedule(o, *, max_states=500000):
    check(type(max_states) is int and max_states>0,"invalid exact reference state limit")
    check(len(o.spacecraft)<=2 and len(o.missions)<=4 and len(o.locations)<=4 and o.horizon-o.time<=12,
          "exact reference supports at most 2 ships, 4 missions, 4 sites, 12 minutes")
    check(not o.busy_ships and not o.pending_jobs and not o.route_reservations and not o.coordinated_members,
          "exact reference requires a fresh non-coordinated observation")
    check(all(s.fuel_capacity<=6 for s in o.spacecraft),"exact reference tank limit is six units")
    check(all(i.production.numerator==i.consumption.numerator==0 for v in o.locations for i in v.resources.values()),
          "exact reference uses static inventories")
    check(not o.infrastructure,"exact reference excludes construction")
    ships = {s.id:s for s in o.spacecraft}
    missions = {m.id:m for m in o.missions}
    resources = {r.id:r for r in o.resources}
    routes = {e.id:e for e in o.routes}
    sites = {v.id:v for v in o.locations}
    stock = {(v.id,r):i.stock if i.available else 0 for v in o.locations for r,i in v.resources.items()}
    best_jobs,best_key,states,complete = (), (F(0),0,F(0),0),0,True

    def tick():
        nonlocal states,complete
        if states>=max_states:
            complete=False
            return False
        states += 1
        return True

    def quality(jobs):
        mids = [mid for j in jobs for mid in j.cargo_assignments]
        value = sum((F(str(missions[m].priority))*F(str(missions[m].importance)) for m in mids),F(0))
        cost = sum((F(str(ships[s].operating_cost))*(step.end-step.start)+routes[step.route_id].fuel
                    for j in jobs for s in j.spacecraft_ids for step in j.steps if step.kind=="travel"),F(0))
        return value,len(mids),-cost,-sum(j.end for j in jobs)

    def storage_fits(jobs):
        events = {}
        for job in jobs:
            m = missions[next(iter(job.cargo_assignments))]
            for step in job.steps:
                if step.kind=="load": events.setdefault((m.origin,m.cargo_type),[]).append((step.start,1,-m.cargo_amount))
                if step.kind=="refuel": events.setdefault((step.location,"fuel"),[]).append((step.start,1,-sum(step.fuel.values())))
            events.setdefault((m.destination,m.cargo_type),[]).append((job.end,0,m.cargo_amount))
        for (v,r),changes in events.items():
            amount = sites[v].resources[r].stock
            for _,_,delta in sorted(changes):
                amount += delta
                if not 0<=amount<=sites[v].resources[r].capacity: return False
        return True

    def extend(jobs,tail,used,occupancy):
        nonlocal best_jobs,best_key
        if not tick(): return
        key = quality(jobs)
        if key>best_key: best_jobs,best_key=tuple(jobs),key
        selected = {mid for j in jobs for mid in j.cargo_assignments}
        for m in o.missions:
            if m.id in selected: continue
            for sid,ship in tail.items():
                if not set(m.required_capabilities)<=set(ship.capabilities) or ship.reliability<=0: continue
                base_volume = sum(resources[r].cargo_volume*q for r,q in ship.cargo.items())
                full_volume = base_volume + resources[m.cargo_type].cargo_volume*m.cargo_amount
                if full_volume>ship.cargo_capacity: continue
                deadline = min(m.deadline,o.horizon)
                previous = next((j.id for j in reversed(jobs) if sid in j.spacecraft_ids),None)

                def walk(position,time,fuel,loaded,steps,withdrawn,occupied):
                    if not tick(): return
                    if loaded and position==m.destination:
                        job = ScheduledJob(f"reference:{len(jobs)}:{m.id}:{sid}",(sid,),{m.id:sid},tuple(steps),
                                           () if previous is None else (previous,))
                        if not storage_fits((*jobs,job)): return
                        updated = dict(tail)
                        updated[sid] = replace(ship,location=position,availability_time=time,current_fuel=fuel)
                        extend((*jobs,job),updated,withdrawn,occupied)
                        return
                    if time>=deadline: return
                    # One-minute waits enumerate every integer departure and refill time.
                    walk(position,time+1,fuel,loaded,steps,withdrawn,occupied)
                    if not complete: return
                    if not loaded and position==m.origin and time>=m.release_time and time+o.loading_minutes<=deadline:
                        resource_key = (position,m.cargo_type)
                        q = withdrawn.get(resource_key,0)+m.cargo_amount
                        if q<=stock.get(resource_key,0):
                            update=dict(withdrawn); update[resource_key]=q
                            step=ScheduleStep("load",time,time+o.loading_minutes,position)
                            walk(position,step.end,fuel,True,(*steps,step),update,occupied)
                    if sites[position].refueling and time+o.refueling_minutes<=deadline:
                        key=(position,"fuel")
                        for amount in range(1,min(ship.fuel_capacity-fuel,stock.get(key,0)-withdrawn.get(key,0))+1):
                            update=dict(withdrawn); update[key]=update.get(key,0)+amount
                            step=ScheduleStep("refuel",time,time+o.refueling_minutes,position,fuel={sid:amount})
                            walk(position,step.end,fuel+amount,loaded,(*steps,step),update,occupied)
                            if not complete: return
                    volume=max(1,full_volume if loaded else base_volume)
                    for edge in o.routes:
                        if edge.origin!=position or not edge.available or edge.reliability<=0 or edge.fuel>fuel: continue
                        duration=max(1,ceil(F(edge.travel_time)/F(str(ship.speed))))
                        end=time+duration
                        if end>deadline or any(occupied.get((edge.id,t),0)+volume>edge.capacity for t in range(time,end)): continue
                        update=dict(occupied)
                        for t in range(time,end): update[edge.id,t]=update.get((edge.id,t),0)+volume
                        step=ScheduleStep("travel",time,end,position,edge.id)
                        walk(edge.destination,end,fuel-edge.fuel,loaded,(*steps,step),withdrawn,update)
                        if not complete: return
                walk(ship.location,max(o.time,ship.availability_time),ship.current_fuel,False,(),used,occupancy)
                if not complete: return
    extend((),ships,{}, {})
    return ReferenceSchedule(best_jobs,best_key[0],complete,states)
