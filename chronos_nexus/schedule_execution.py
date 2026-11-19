"""Physical execution of indivisible scheduled operations, including fleets."""

from collections import defaultdict
from dataclasses import dataclass, replace
from fractions import Fraction as F
from math import ceil

from .output import RefuelingRecord, Replanning
from .prediction import DeliveryPromise
from .schedule_validation import cancellation_closure, job_assignments


@dataclass
class RunningJob:
    job: object
    generation: int
    index: int = 0
    token: int = 0
    edge: object = None
    remaining: int = 0
    total: int = 0
    in_step: bool = False
    loaded: bool = False


class ScheduleExecution:
    def __init__(self, simulator):
        self.sim = simulator
        self.pending, self.active, self.holds = {}, {}, {}
        self.history = []
        self.started = set()
        self.serial = 0

    def members(self, runtime):
        return tuple(s for s in runtime.job.spacecraft_ids if s not in self.sim.destroyed)

    def busy(self):
        return {s for j,_ in self.pending.values() for s in j.spacecraft_ids} | {s for r in self.active.values() for s in self.members(r)}

    def active_ships(self):
        return {s for r in self.active.values() for s in self.members(r)}

    def occupancy(self, edge):
        return sum(self.sim._volume(s) for r in self.active.values() if r.edge is not None and r.edge.id==edge for s in self.members(r))

    def withdrawals(self):
        return tuple((owner,v,r,q,max(self.sim.time,t)) for owner,rows in self.holds.items() for v,r,q,t in rows)

    def promises(self):
        output = []
        jobs = [(j,False) for j,_ in self.pending.values()]+[(r.job,r.loaded) for r in self.active.values()]
        for job,loaded in jobs:
            load = next(s for s in job.steps if s.kind=="load")
            eta = job.end if job.end>=self.sim.time and not set(job.spacecraft_ids)&self.sim.disabled else None
            for mid,sid in job.cargo_assignments.items():
                if sid in self.sim.destroyed: continue
                m = self.sim.missions[mid]
                output.append(DeliveryPromise(mid,m.origin,m.destination,m.cargo_type,m.cargo_amount,
                                              max(self.sim.time,load.start) if not loaded else load.start,eta,loaded))
        return tuple(output)

    def commit(self, plan, validation):
        self.invalidate(tuple(validation.cancelled),"atomic replacement and downstream release",
                        tuple(mid for j in plan.jobs for mid in j.cargo_assignments))
        for job in plan.jobs:
            self.serial += 1
            self.pending[job.id] = (job,self.serial)
            self.holds[job.id] = [(v,r,q,t) for owner,v,r,q,t in validation.withdrawals if owner==job.id]
            for mid in job.cargo_assignments: self.sim.status[mid] = "scheduled"
            self.history.append(job)
            self.sim.history.extend(job_assignments(job,self.sim.missions))
            self.sim._push(job.start,5,job.id,"job_start",(job.id,self.serial))
        self.sim.reservations.entries.extend(validation.reservations)

    def invalidate(self, roots, reason, repaired=()):
        if not roots: return
        removed = cancellation_closure(tuple(j for j,_ in self.pending.values()),roots)
        invalidated = []
        for jid in sorted(removed):
            job,_ = self.pending.pop(jid)
            self.holds.pop(jid,None)
            self.sim.reservations.release(jid)
            for mid in job.cargo_assignments:
                invalidated.append(mid)
                if self.sim.status[mid] not in ("failed","cancelled"):
                    self.sim.status[mid] = "pending"
                self.sim.reasons[mid] = reason
                self.sim.audit.append((self.sim.time,"invalidated",mid))
        self.sim.version += 1
        retained = tuple(sorted(mid for j,_ in self.pending.values() for mid in j.cargo_assignments))
        self.sim.replanning.append(Replanning(f"schedule_change:{self.sim.time}:{self.sim.version}",
                                              tuple(invalidated),retained,repaired,reason))

    def descendants(self, jid, reason):
        roots = tuple(j.id for j,_ in self.pending.values() if jid in j.predecessors)
        self.invalidate(roots,reason)

    def cancel_mission(self, mid, reason):
        roots = tuple(j.id for j,_ in self.pending.values() if mid in j.cargo_assignments)
        if not roots: return False
        self.invalidate(roots,reason)
        return True

    def _consume(self, jid, site, resource, amount):
        stock = self.sim.sites[site].stock[resource]
        stock.amount -= amount
        rows = self.holds[jid]
        for i,(v,r,q,_) in enumerate(rows):
            if (v,r,q)==(site,resource,amount):
                rows.pop(i)
                return
        raise AssertionError("missing committed resource withdrawal")

    def start(self, payload):
        jid,generation = payload
        if jid not in self.pending or self.pending[jid][1]!=generation: return
        job,_ = self.pending[jid]
        busy = self.active_ships() | set(self.sim.trips) | self.sim.disabled | self.sim.destroyed | self.sim.refueling
        if (set(job.spacecraft_ids)&busy or any(self.sim.ships[s].location!=job.steps[0].location
                or self.sim.ships[s].availability_time>self.sim.time for s in job.spacecraft_ids)
                or any(p in self.pending or p in self.active for p in job.predecessors)
                or any(self.sim.status[m]=="failed" for m in job.cargo_assignments)):
            self.invalidate((jid,),"predecessor/ship no longer ready; downstream reservations released")
            return
        self.pending.pop(jid)
        self.started.add(jid)
        runtime = RunningJob(job,generation)
        self.active[jid] = runtime
        for mid in job.cargo_assignments:
            self.sim.status[mid] = "in_progress"
            self.sim.audit.append((self.sim.time,"departure",mid))
        self.begin(runtime)

    def begin(self, runtime):
        sim,job = self.sim,runtime.job
        members = self.members(runtime)
        if not members:
            self.finish(runtime)
            return
        if runtime.in_step or set(members)&sim.disabled: return
        if runtime.index==len(job.steps):
            self.finish(runtime)
            return
        step = job.steps[runtime.index]
        if sim.time<step.start:
            sim._push(step.start,5,job.id,"job_resume",(job.id,runtime.generation))
            return
        if any(sim.ships[s].location!=step.location for s in members): return
        duration = step.end-step.start
        if step.kind=="travel":
            edge = sim.routes[step.route_id]
            if not edge.available or edge.reliability<=0 or any(sim.ships[s].current_fuel<edge.fuel for s in members): return
            volume = sum(sim._volume(s) for s in members)
            if sim._used(edge.id)+volume>edge.capacity: return
            # Common slowest speed, synchronized arrival; independent per-member
            # draws. Surviving original members remain together after a loss.
            speed = min(F(str(sim.ships[s].speed)) for s in job.spacecraft_ids)
            durations = []
            for sid in members:
                ship = sim.ships[sid]
                sim.ships[sid] = replace(ship,current_fuel=ship.current_fuel-edge.fuel)
                sim.fuel_burned += edge.fuel
                sim.ledger.add("consumed","fuel",edge.fuel)
                multiplier = F(1)
                if edge.travel_distribution:
                    u,total = sim._rng.random(),0
                    for outcome in edge.travel_distribution:
                        total += float(outcome.probability.fraction)
                        if u<total:
                            multiplier = outcome.multiplier.fraction
                            break
                travel = max(1,ceil(F(edge.travel_time)*multiplier/speed))
                if sim._rng.random() >= edge.reliability*ship.reliability:
                    sim._destroy(sid,"scheduled transit failure")
                else: durations.append(travel)
            if not durations:
                self.finish(runtime)
                return
            duration = max(durations)
            runtime.edge = edge
            for sid in self.members(runtime): sim.audit.append((sim.time,"entry",edge.id,sid,sim._used(edge.id)))
        elif step.kind=="load":
            if any(sim.time>sim.missions[mid].deadline for mid,s in job.cargo_assignments.items() if s in members):
                self.finish(runtime)
                return
            needed = defaultdict(int)
            for mid,sid in job.cargo_assignments.items():
                if sid in members:
                    m = sim.missions[mid]
                    needed[m.cargo_type] += m.cargo_amount
            if any(not sim.sites[step.location].stock[r].available or sim.sites[step.location].stock[r].amount<q for r,q in needed.items()): return
            for mid,sid in job.cargo_assignments.items():
                if sid not in members: continue
                m,ship = sim.missions[mid],sim.ships[sid]
                self._consume(job.id,step.location,m.cargo_type,m.cargo_amount)
                cargo = dict(ship.cargo)
                cargo[m.cargo_type] = cargo.get(m.cargo_type,0)+m.cargo_amount
                sim.ships[sid] = replace(ship,cargo=cargo)
            runtime.loaded = True
        else:
            amounts = {s:q for s,q in step.fuel.items() if s in members}
            if not sim.sites[step.location].refueling: return
            if amounts:
                stock = sim.sites[step.location].stock.get("fuel")
                if stock is None or not stock.available or stock.amount<sum(amounts.values()): return
            for sid,q in amounts.items():
                ship = sim.ships[sid]
                if ship.current_fuel+q>ship.fuel_capacity: return
            for sid,q in amounts.items():
                self._consume(job.id,step.location,"fuel",q)
                sim.ships[sid] = replace(sim.ships[sid],current_fuel=sim.ships[sid].current_fuel+q)
                sim.refuel_history.append(RefuelingRecord(sid,step.location,sim.time,sim.time+duration,q))
                sim.audit.append((sim.time,"refuel",sid))
        runtime.in_step = True
        runtime.remaining = runtime.total = duration
        runtime.token += 1
        sim._push(sim.time+duration,1,job.id,"job_done",(job.id,runtime.generation,runtime.token))

    def complete_step(self,payload):
        jid,generation,token = payload
        r = self.active.get(jid)
        if r is None or (r.generation,r.token)!=(generation,token) or not r.in_step: return
        if r.edge is not None:
            for sid in self.members(r): self.sim.ships[sid] = replace(self.sim.ships[sid],location=r.edge.destination)
        if self.sim.time>r.job.steps[r.index].end: self.descendants(jid,"predecessor delayed")
        r.edge,r.in_step = None,False
        r.index += 1
        if r.index==len(r.job.steps): self.finish(r)

    def finish(self,r):
        sim,job = self.sim,r.job
        self.active.pop(job.id,None)
        self.holds.pop(job.id,None)
        sim.reservations.release(job.id)
        for mid,sid in job.cargo_assignments.items():
            if sid in sim.destroyed: continue
            m,ship = sim.missions[mid],sim.ships[sid]
            if r.loaded and ship.location==m.destination:
                stock = sim.sites[m.destination].stock[m.cargo_type]
                accepted = min(m.cargo_amount,int(stock.capacity-stock.amount))
                stock.amount += accepted
                sim.sites[m.destination].received[m.cargo_type] += accepted
                sim.ledger.add("delivered",m.cargo_type,accepted)
                sim.ledger.add("waste",m.cargo_type,m.cargo_amount-accepted)
                cargo = dict(ship.cargo)
                cargo[m.cargo_type] -= m.cargo_amount
                sim.ships[sid] = replace(ship,cargo={k:v for k,v in cargo.items() if v})
                if sim.status[mid]!="failed":
                    sim.status[mid] = "completed" if sim.time<=m.deadline and accepted==m.cargo_amount else "failed"
                sim.reasons[mid] = "delivered" if sim.status[mid]=="completed" else "late or insufficient accepted delivery"
                sim.audit.append((sim.time,"delivery",mid,accepted))
            else:
                sim.status[mid],sim.reasons[mid] = "failed","preparation failed before loading"
        for sid in self.members(r): sim.ships[sid] = replace(sim.ships[sid],availability_time=sim.time)
        if sim.time>job.end: self.descendants(job.id,"predecessor completed late")

    def integrate(self,elapsed):
        sim = self.sim
        for r in self.active.values():
            members = self.members(r)
            paused = bool(set(members)&sim.disabled)
            active = 0 if paused else min(elapsed,r.remaining)
            if r.edge is not None:
                for sid in members:
                    sim.operating_cost += elapsed*sim.ships[sid].operating_cost
                    sim.risk += elapsed*r.edge.risk
                    sim.distance += r.edge.distance*active/r.total
            if r.in_step: r.remaining -= active

    def pause(self,sid):
        for r in self.active.values():
            if sid in r.job.spacecraft_ids and r.in_step: r.token += 1

    def recover(self,sid):
        for r in self.active.values():
            if sid in r.job.spacecraft_ids and r.in_step and not set(self.members(r))&self.sim.disabled:
                r.token += 1
                self.sim._push(self.sim.time+r.remaining,1,r.job.id,"job_done",(r.job.id,r.generation,r.token))

    def destroyed(self,sid):
        self.invalidate(tuple(j.id for j,_ in self.pending.values() if sid in j.spacecraft_ids),"member destroyed")
        for r in self.active.values():
            for mid,member in r.job.cargo_assignments.items():
                if member==sid:
                    self.sim.status[mid],self.sim.reasons[mid] = "failed","spacecraft destroyed"
            if sid in r.job.spacecraft_ids and r.in_step and not set(self.members(r))&self.sim.disabled:
                r.token += 1
                self.sim._push(self.sim.time+r.remaining,1,r.job.id,"job_done",(r.job.id,r.generation,r.token))

    def live(self,kind,payload):
        jid,generation,*token = payload
        if kind=="job_start": return jid in self.pending and self.pending[jid][1]==generation
        r = self.active.get(jid)
        if r is None or r.generation!=generation: return False
        if kind=="job_done": return r.in_step and r.token==token[0] and not set(self.members(r))&self.sim.disabled
        return not r.in_step

    def retry(self):
        for r in list(self.active.values()):
            if not r.in_step: self.begin(r)
