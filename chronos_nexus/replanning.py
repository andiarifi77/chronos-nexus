"""Dependency-directed invalidation and bounded opportunity reconsideration."""

from dataclasses import dataclass, replace

from .dependencies import DependencyIndex, job_keys, opportunity_jobs
from .output import Replanning
from .retained_validation import validate_legacy, validate_retained_job
from .simulation_metrics import mission_weight
from .validation import ValidationError, check


@dataclass(frozen=True)
class Change:
    id: str
    kind: str
    keys: tuple
    opportunity: bool = False
    global_opportunity: bool = False


class RepairManager:
    def __init__(self, sim, mode="incremental", opportunity_limit=12):
        check(mode in ("incremental","full"), "unknown replanning mode")
        check(type(opportunity_limit) is int and opportunity_limit>=0, "invalid opportunity limit")
        self.sim, self.mode, self.opportunity_limit = sim,mode,opportunity_limit
        self.index = DependencyIndex()
        self.changes, self.affected, self.records = [],set(),[]
        self.public_changes, self.reconsider = (),frozenset()
        self.overdue = set()
        self.statistics = {k:0 for k in ("batches","changes","affected_decisions","validations","invalidated_jobs",
                                         "invalidated_legacy","retained_jobs","opportunity_candidates","opportunity_omitted")}

    def pending_missions(self):
        return set(self.sim.pending) | {mid for j,_ in self.sim.scheduling.pending.values() for mid in j.cargo_assignments}

    def note(self, identifier, kind, keys, *, opportunity=False, global_opportunity=False):
        change = Change(identifier,kind,tuple(keys),opportunity,global_opportunity)
        self.changes.append((change,self.pending_missions()))
        self.affected.update(self.index.descendants(self.index.affected(change.keys)))

    def track_job(self, job, first_step=0):
        self.index.put(("job",job.id), job_keys(job,self.sim.missions,self.sim.routes,
                       self.sim.reservations.entries,first_step=first_step), (("job",p) for p in job.predecessors))

    def track_legacy(self, a):
        m = self.sim.missions[a.mission_id]
        keys = {("ship",a.spacecraft_id),("mission",m.id),("promise",m.id),
                ("location",m.origin),("location",m.destination),
                ("inventory",(m.origin,m.cargo_type)),("inventory",(m.destination,m.cargo_type))}
        for e in a.route_ids: keys.update((("route",e),("occupancy",e)))
        keys.update(("reservation",r) for r in self.sim.reservations.entries if r.owner==m.id)
        keys.update(("fleet",f.id) for f in self.sim.fleets if a.spacecraft_id in f.spacecraft_ids)
        self.index.put(("legacy",m.id),keys)

    def track_build(self, f):
        self.index.put(("build",f.id), {("location",f.location)} |
                       {("inventory",(f.location,r)) for r in set(f.materials)|set(f.production_delta)|set(f.consumption_delta)})

    def remove(self, kind, identifier):
        owner = (kind,identifier)
        self.index.remove(owner)
        self.overdue = {row for row in self.overdue if row[:2]!=owner}

    def observe_delays(self):
        """Only missed nominal times are evidence; never inspect sampled duration."""
        sim = self.sim
        for r in sim.scheduling.active.values():
            step = r.job.steps[r.index]
            late = sim.time>=step.end if r.in_step else sim.time>step.start
            key = ("job",r.job.id,r.index)
            if late and key not in self.overdue:
                self.overdue.add(key)
                keys = [("ship",s) for s in r.job.spacecraft_ids]
                if r.edge is not None: keys.append(("occupancy",r.edge.id))
                self.note(f"delay:{r.job.id}:{r.index}:{sim.time}","observed_delay",keys)
        for sid,trip in sim.trips.items():
            from .reservations import duration
            end = trip.assignment.departure + sum(duration(sim.routes[e],sim.ships[sid])
                                                   for e in trip.assignment.route_ids[:trip.leg+1])
            key = ("legacy",trip.assignment.mission_id,trip.leg)
            if trip.edge is not None and sim.time>=end and key not in self.overdue:
                self.overdue.add(key)
                self.note(f"delay:{sid}:{sim.time}","observed_delay",(("occupancy",trip.edge.id),("ship",sid)))

    def process(self):
        sim, stats = self.sim,self.statistics
        self.public_changes, self.reconsider, self.records = (),frozenset(),[]
        self.observe_delays()
        if not self.changes: return
        stats["batches"] += 1
        stats["changes"] += len(self.changes)
        candidates = set(self.affected)
        if self.mode=="full":
            candidates.update(("job",j) for j in sim.scheduling.pending)
            candidates.update(("legacy",m) for m in sim.pending)
        stats["affected_decisions"] += len(candidates)
        # Check earlier prefixes first; invalidating a prefix atomically removes
        # descendants and their holds, so no later check relies on that prefix.
        jobs = sorted((j for j,_ in sim.scheduling.pending.values() if ("job",j.id) in candidates),
                      key=lambda j:(j.start,j.id))
        for job in jobs:
            if job.id not in sim.scheduling.pending: continue
            stats["validations"] += 1
            try: validate_retained_job(sim.decision_view(),job.id)
            except ValidationError as exc:
                sim.scheduling.invalidate((job.id,),f"dependency repair: {exc}")
        for mid in sorted(m for kind,m in candidates if kind=="legacy"):
            if mid not in sim.pending: continue
            stats["validations"] += 1
            try: validate_legacy(sim.decision_view(),sim.pending[mid])
            except ValidationError as exc:
                sim._invalidate(mid,f"dependency repair: {exc}")
        opportunity = any(c.opportunity for c,_ in self.changes)
        global_opportunity = any(c.global_opportunity for c,_ in self.changes)
        if opportunity:
            contenders = [j for j,_ in sim.scheduling.pending.values()
                          if global_opportunity or ("job",j.id) in candidates]
            if global_opportunity and contenders:
                contenders = opportunity_jobs(sim.decision_view(),contenders,
                                               (key for c,_ in self.changes if c.global_opportunity for key in c.keys))
            contenders.sort(key=lambda j:(sum(mission_weight(sim.missions[m])
                                               for m in j.cargo_assignments), j.start,j.id))
            self.reconsider = frozenset(j.id for j in contenders[:self.opportunity_limit])
            stats["opportunity_candidates"] += len(self.reconsider)
            stats["opportunity_omitted"] += max(0,len(contenders)-self.opportunity_limit)
        after = self.pending_missions()
        stats["retained_jobs"] += len(sim.scheduling.pending)
        for change,before in self.changes:
            self.records.append(len(sim.replanning))
            sim.replanning.append(Replanning(change.id,tuple(sorted(before-after)),tuple(sorted(before&after)),(),
                                             f"{self.mode}: validate affected promises; bounded opportunity repair ({change.kind})"))
        self.public_changes = tuple(c for c,_ in self.changes)
        self.changes.clear()
        self.affected.clear()

    def accepted(self, proposal):
        repaired = {a.mission_id for a in proposal.plan.assignments}
        repaired.update(mid for j in proposal.plan.jobs for mid in j.cargo_assignments)
        if not repaired:
            self.records.clear()
            return
        for index in self.records:
            old = self.sim.replanning[index]
            self.sim.replanning[index] = replace(old,repaired=tuple(sorted(repaired)),
                                                retained=tuple(m for m in old.retained if m not in repaired))
        self.records.clear()
