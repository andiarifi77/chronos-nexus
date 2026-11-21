"""Constraint-aware greedy construction with bounded, transactional order search."""

from collections import defaultdict
from dataclasses import dataclass, replace
from fractions import Fraction as F
import heapq
from math import ceil

from .allocation import AllocationPolicy, allocate
from .models import Mission
from .output import AllocationDemand, Plan, ScheduleStep, ScheduledJob
from .planning import BaselinePlanner, Proposal
from .prediction import predict
from .reservations import Reservation, Reservations
from .schedule_validation import released_observation, validate_schedule
from .validation import check, ValidationError
from .search_budget import charge
from .simulation_metrics import mission_weight


@dataclass(frozen=True)
class SchedulingLimits:
    missions: int = 64
    units: int = 32
    path_states: int = 1500
    path_generated: int = 4000
    local_trials: int = 12
    bound_caches: int = 16

    def __post_init__(self):
        for name in ("missions","units","path_states","path_generated","local_trials","bound_caches"):
            value = getattr(self,name)
            check(type(value) is int and value >= (0 if name=="local_trials" else 1), f"invalid {name} limit")


def schedule_quality(jobs, missions, ships, routes, risk_weight=0, uncertainty_policy=None, observation=None):
    """Weighted whole missions, then count, then nominal operating/fuel cost/time."""
    mids = {mid for j in jobs for mid in j.cargo_assignments}
    value = sum((F(str(missions[m].priority))*F(str(missions[m].importance)) for m in mids),F(0))
    if uncertainty_policy is not None:
        from .uncertainty import job_probability
        value = sum((job_probability(observation,j,jobs,uncertainty_policy).success *
                     sum(F(str(missions[m].priority))*F(str(missions[m].importance)) for m in j.cargo_assignments)
                     for j in jobs), F(0))
    cost = F(0)
    for j in jobs:
        for step in j.steps:
            if step.kind=="travel":
                cost += sum(F(str(ships[s].operating_cost))*(step.end-step.start)+routes[step.route_id].fuel
                            for s in j.spacecraft_ids)
                cost += F(str(risk_weight))*F(str(routes[step.route_id].risk))*(step.end-step.start)*len(j.spacecraft_ids)
    return value,len(mids),-cost,-sum(j.end for j in jobs)


def _earliest(entries, edge, time, duration, volume, deadline):
    if volume > edge.capacity: return None
    starts = {time}
    starts.update(r.end for r in entries if r.edge==edge.id and time<r.end<=deadline-duration)
    for start in sorted(starts):
        if start+duration<=deadline and Reservations.fits(entries,Reservation("candidate",edge.id,start,start+duration,volume),edge.capacity):
            return start
    return None


def find_leg(o, members, destination, time, deadline, budget, reservations, limits, stats, cache, risk_weight=0,
             uncertainty_policy=None):
    """Bounded time/fuel/withdrawal labels, explicit waiting and site refueling."""
    locations = {v.id:v for v in o.locations}
    resources = {r.id:r for r in o.resources}
    speed = min(F(str(s.speed)) for s in members)
    volume = sum(max(1,sum(resources[r].cargo_volume*q for r,q in s.cargo.items())) for s in members)
    bound_key = (destination,speed,volume,min(s.fuel_capacity for s in members))
    if "graph" not in cache:
        outgoing,reverse = defaultdict(list),defaultdict(list)
        for e in o.routes:
            stats["heuristic_edges"] += 1
            if e.available and e.reliability>0:
                outgoing[e.origin].append(e)
                reverse[e.destination].append(e)
        cache["graph"] = outgoing,reverse
    outgoing,reverse = cache["graph"]
    if bound_key not in cache:
        if hasattr(cache,"retained"): cache.retained.discard(bound_key)
        lower,queue = {destination:0},[(0,destination)]
        while queue:
            charge("bound_nodes")
            d,v = heapq.heappop(queue)
            if lower[v]!=d: continue
            stats["heuristic_nodes"] += 1
            for e in reverse[v]:
                stats["heuristic_edges"] += 1
                if e.capacity<volume or e.fuel>bound_key[-1]: continue
                candidate = d+max(1,ceil(F(e.travel_time)/speed))
                if candidate<lower.get(e.origin,float("inf")):
                    lower[e.origin]=candidate
                    heapq.heappush(queue,(candidate,e.origin))
        if len(cache)-1>=limits.bound_caches:
            victim = next(k for k in cache if k!="graph")
            cache.pop(victim)
            if hasattr(cache,"retained"): cache.retained.discard(victim)
        cache[bound_key] = lower
    lower = cache[bound_key]
    if bound_key in getattr(cache,"retained",()):
        stats["reused_bounds"] += 1
        cache.retained.discard(bound_key)
    if time+lower.get(members[0].location,float("inf"))>deadline: return None
    initial = (members[0].location,time,tuple(s.current_fuel for s in members),(),budget,F(0),F(0),F(1))
    heap, serial, generated, expanded = [(time,0,-sum(initial[2]),0,initial)],0,1,0
    seen = set()
    while heap and expanded<limits.path_states:
        _,cost,_,_,(position,at,fuel,steps,stock,risk,uncertainty,survival) = heapq.heappop(heap)
        key = (position,at,fuel,tuple(sorted(stock.used.items())),tuple(sorted(stock.latest.items())),uncertainty,survival)
        if key in seen: continue
        seen.add(key)
        expanded += 1
        charge("path_expanded")
        stats["path_expanded"] += 1
        if position==destination:
            return steps,tuple(replace(s,location=position,availability_time=at,current_fuel=f)
                               for s,f in zip(members,fuel)),stock
        next_labels = []
        for e in outgoing[position]:
            duration = max(1,ceil(F(e.travel_time)/speed))
            if any(f<e.fuel for f in fuel): continue
            start = _earliest(reservations,e,at,duration,volume,deadline)
            if start is None: continue
            step = ScheduleStep("travel",start,start+duration,position,e.id)
            price = sum(float(s.operating_cost)*duration+e.fuel for s in members)
            preference = F(0)
            probability = survival
            if uncertainty_policy is not None:
                from .uncertainty import edge_preferences
                for member in members: probability *= F(str(e.reliability))*F(str(member.reliability))
                if probability < F(str(uncertainty_policy.min_survival)): continue
                loss, delay = edge_preferences(e,members)
                preference = F(str(uncertainty_policy.reliability_weight*loss+uncertainty_policy.delay_weight*delay))
            next_labels.append((start+duration,cost+price,(e.destination,start+duration,
                               tuple(f-e.fuel for f in fuel),steps+(step,),stock,
                               risk+F(str(e.risk))*duration*len(members),uncertainty+preference,probability)))
        if locations[position].refueling and at+o.refueling_minutes<=deadline:
            options = {tuple(s.fuel_capacity-f for s,f in zip(members,fuel))}
            options.update(tuple(max(0,e.fuel-f) for f in fuel) for e in outgoing[position])
            for amounts in sorted(options):
                if not any(amounts) or any(f+q>s.fuel_capacity for s,f,q in zip(members,fuel,amounts)): continue
                trial = stock.copy()
                try: trial.take(position,"fuel",sum(amounts),at)
                except ValidationError: continue
                step = ScheduleStep("refuel",at,at+o.refueling_minutes,position,
                                    fuel={s.id:q for s,q in zip(members,amounts) if q})
                next_labels.append((step.end,cost,(position,step.end,tuple(f+q for f,q in zip(fuel,amounts)),steps+(step,),trial,risk,uncertainty,survival)))
        for end,price,label in next_labels:
            if end+lower.get(label[0],float("inf"))>deadline: continue
            if generated>=limits.path_generated:
                stats["incomplete_paths"] += 1
                return None
            serial += 1
            generated += 1
            charge("path_generated")
            stats["path_generated"] += 1
            heapq.heappush(heap,(end+F(str(risk_weight))*label[5]+label[6],price,-sum(label[2]),serial,label))
    if heap: stats["incomplete_paths"] += 1
    return None


class GreedyScheduler(BaselinePlanner):
    """Whole missions and coordinated fleets; finite order-neighborhood search."""
    def __init__(self, *, allocation=True, allocation_policy=None, limits=None, infrastructure_policy=None,
                 replanning="incremental", reuse_bounds=False, risk_weight=1, opportunity_limit=12, uncertainty_policy=None):
        from .infrastructure import InfrastructurePolicy
        super().__init__(allocation=allocation,allocation_policy=allocation_policy,
                         infrastructure_policy=infrastructure_policy or InfrastructurePolicy())
        self.schedule_limits = limits or SchedulingLimits()
        check(replanning in ("incremental","full"), "unknown replanning mode")
        check(type(reuse_bounds) is bool, "invalid bound reuse flag")
        check(type(opportunity_limit) is int and opportunity_limit>=0, "invalid opportunity limit")
        check(type(risk_weight) in (int,float) and 0<=risk_weight<float("inf"), "invalid scheduling risk weight")
        self.replanning_mode, self.reuse_bounds, self.risk_weight = replanning,reuse_bounds,risk_weight
        self.opportunity_limit = opportunity_limit
        self.uncertainty_policy = uncertainty_policy
        self._known_missions = set()
        self.scheduling_statistics = {k:0 for k in ("calls","candidate_jobs","path_expanded","path_generated",
                                                   "incomplete_paths","local_trials","accepted_moves","rollbacks",
                                                   "replacements","candidate_reductions","heuristic_nodes","heuristic_edges",
                                                   "allocation_candidates","bound_signature_edges","bound_invalidations","reused_bounds",
                                                   "retention_checks")}
        from .path_reuse import BoundTables
        self._path_bounds = BoundTables()

    def _job(self,o,state,jobs,unit,tasks,fleet_id):
        members = tuple(state.ships[s] for s in unit)
        if len({s.location for s in members})!=1 or any(s.reliability<=0 for s in members): return None
        by_id = {m.id:m for m in o.missions}
        mission = by_id[next(iter(tasks))]
        deadline = min(o.horizon,*(by_id[mid].deadline for mid in tasks))
        start = max(o.time,*(s.availability_time for s in members))
        budget = state.budget.copy()
        try:
            for mid in tasks:
                m = by_id[mid]
                budget.take(m.origin,m.cargo_type,m.cargo_amount,start)
        except ValidationError: return None
        entries = (*o.route_reservations,*state.reservations)
        before = find_leg(o,members,mission.origin,start,deadline,budget,entries,self.schedule_limits,self.scheduling_statistics,
                          self._path_bounds,self.risk_weight,self.uncertainty_policy)
        if before is None: return None
        prep,members,budget = before
        at = max(*(s.availability_time for s in members),*(by_id[mid].release_time for mid in tasks))
        if at+o.loading_minutes>deadline: return None
        try:
            for mid in tasks:
                m = by_id[mid]
                budget.take(m.origin,m.cargo_type,0,at)
        except ValidationError: return None
        load = ScheduleStep("load",at,at+o.loading_minutes,mission.origin)
        loaded = []
        for s in members:
            cargo = dict(s.cargo)
            for mid,sid in tasks.items():
                if sid==s.id:
                    m = by_id[mid]
                    cargo[m.cargo_type] = cargo.get(m.cargo_type,0)+m.cargo_amount
            loaded.append(replace(s,cargo=cargo,availability_time=load.end))
        after = find_leg(o,tuple(loaded),mission.destination,load.end,deadline,budget,entries,
                         self.schedule_limits,self.scheduling_statistics,self._path_bounds,self.risk_weight,self.uncertainty_policy)
        if after is None: return None
        travel,_,_ = after
        latest = {sid:j.id for j in jobs for sid in j.spacecraft_ids}
        predecessors = tuple(sorted({latest[s] for s in unit if s in latest}))
        jid = f"schedule:{o.version}:{mission.id}:{','.join(unit)}"
        while jid in by_id or any(j.id==jid for j in (*o.pending_jobs,*jobs)) or jid in o.active_job_ids: jid += ":next"
        job = ScheduledJob(jid,tuple(unit),tasks,prep+(load,)+travel,predecessors,fleet_id)
        if self.uncertainty_policy is not None:
            from .uncertainty import job_probability
            probability = job_probability(o,job,jobs,self.uncertainty_policy)
            if (probability.survival < F(str(self.uncertainty_policy.min_survival)) or
                probability.on_time_given_survival < F(str(self.uncertainty_policy.min_on_time))): return None
        return job

    def construct(self,o,base,order,export_limits=None):
        resources = {r.id:r for r in o.resources}
        fleet_members = {s for f in o.fleets if f.coordinated for s in f.spacecraft_ids}
        units = [(None,(s.id,)) for s in sorted(o.spacecraft,key=lambda s:s.id)
                 if s.id not in fleet_members and s.id not in o.busy_ships]
        units += [(f.id,tuple(sorted(f.spacecraft_ids))) for f in o.fleets if f.coordinated
                  and all(s in {x.id for x in o.spacecraft} and s not in o.busy_ships for s in f.spacecraft_ids)]
        if len(units)>self.schedule_limits.units: self.scheduling_statistics["candidate_reductions"] += 1
        units = units[:self.schedule_limits.units]
        endpoints = defaultdict(list)
        for m in order: endpoints[m.origin,m.destination].append(m)
        jobs,seen,exports = [],set(o.assigned_missions),defaultdict(int)
        state = validate_schedule(o,base)
        for m in order:
            charge()
            if m.id in seen: continue
            best = None
            for fleet_id,unit in units:
                if any((m.id, sid) in getattr(self, "excluded_assignments", ()) for sid in unit):
                    continue
                tasks,used = {},set()
                partition_amounts = defaultdict(int)
                for candidate in (m,*[x for x in endpoints[m.origin,m.destination] if x.id!=m.id]):
                    if candidate.id in seen: continue
                    if candidate.id in o.generated_missions and export_limits is not None:
                        key = (candidate.origin,candidate.cargo_type)
                        planned = partition_amounts[key]
                        if exports[key]+planned+candidate.cargo_amount>export_limits.get(key,0): continue
                    for sid in unit:
                        ship = state.ships[sid]
                        volume = sum(resources[r].cargo_volume*q for r,q in ship.cargo.items())
                        if sid not in used and set(candidate.required_capabilities)<=set(ship.capabilities) and volume+resources[candidate.cargo_type].cargo_volume*candidate.cargo_amount<=ship.cargo_capacity:
                            tasks[candidate.id] = sid
                            partition_amounts[candidate.origin,candidate.cargo_type] += candidate.cargo_amount
                            used.add(sid)
                            break
                    if candidate.id==m.id and m.id not in tasks: break
                    if len(used)==len(unit): break
                if m.id not in tasks: continue
                variants = [tasks] if len(tasks)==1 else [tasks,{m.id:tasks[m.id]}]
                for partition in variants:
                    self.scheduling_statistics["candidate_jobs"] += 1
                    charge("schedule_candidates")
                    job = self._job(o,state,jobs,unit,partition,fleet_id)
                    if job is None: continue
                    proposal = replace(base,plan=replace(base.plan,jobs=tuple(jobs+[job])))
                    try: validated = validate_schedule(o,proposal)
                    except ValidationError: continue
                    value = sum(F(str(x.priority))*F(str(x.importance)) for x in order if x.id in partition)
                    if self.uncertainty_policy is not None:
                        from .uncertainty import job_probability
                        value *= job_probability(o,job,jobs,self.uncertainty_policy).success
                    choice = (-value,job.end,job.id,job,validated)
                    if best is None or choice[:3]<best[:3]: best = choice
            if best is not None:
                _,_,_,job,state = best
                jobs.append(job)
                seen.update(job.cargo_assignments)
                for x in order:
                    if x.id in job.cargo_assignments and x.id in o.generated_missions:
                        exports[x.origin,x.cargo_type] += x.cargo_amount
        return replace(base,plan=replace(base.plan,jobs=tuple(jobs)))

    def try_improvement(self,o,incumbent,candidate):
        maps = ({m.id:m for m in (*o.missions,*candidate.plan.transport_requests)},
                {s.id:s for s in o.spacecraft},{e.id:e for e in o.routes})
        try: validate_schedule(o,candidate)
        except ValidationError:
            self.scheduling_statistics["rollbacks"] += 1
            return incumbent
        if schedule_quality(candidate.plan.jobs,*maps,self.risk_weight,self.uncertainty_policy,o)>schedule_quality(incumbent.plan.jobs,*maps,self.risk_weight,self.uncertainty_policy,o):
            self.scheduling_statistics["accepted_moves"] += 1
            return candidate
        self.scheduling_statistics["rollbacks"] += 1
        return incumbent

    def __call__(self,observation):
        from .allocation import _after_schedule
        stats = self.scheduling_statistics
        stats["calls"] += 1
        self._path_bounds.prepare(observation.routes,stats,self.reuse_bounds)
        before_states = stats["path_generated"]
        before_nodes = stats["path_expanded"]+stats["heuristic_nodes"]
        reconsider = set(observation.reconsider_jobs)
        missions = {m.id:m for m in observation.missions}
        # Pure API callers may provide new snapshots without a simulator change
        # journal. Newly revealed unassigned missions still trigger opportunities.
        if any(m not in self._known_missions and m not in observation.assigned_missions for m in missions):
            from .dependencies import opportunity_jobs
            new_keys = [("location",m.origin) for m in missions.values()
                        if m.id not in self._known_missions and m.id not in observation.assigned_missions]
            contenders = sorted(opportunity_jobs(observation,observation.pending_jobs,new_keys),key=lambda j:(sum(mission_weight(missions[m])
                                                                          for m in j.cargo_assignments),j.start,j.id))
            reconsider.update(j.id for j in contenders[:self.opportunity_limit])
        self._known_missions.update(missions)
        roots = tuple(j.id for j in observation.pending_jobs if not set(j.spacecraft_ids)&observation.fixed_busy_ships
                      and (self.replanning_mode=="full" or j.id in reconsider))
        o,removed = released_observation(observation,roots)
        # Construction and scheduling share one final atomic resource validation.
        construction = super().schedule(replace(o,missions=(),spacecraft=()))
        shadow = _after_schedule(o,construction)
        policy = self.allocation_policy or AllocationPolicy(horizon=o.planning_horizon)
        horizon = min(policy.horizon,o.planning_horizon)
        pending_generated = o.generated_missions-o.assigned_missions
        safety = predict(replace(shadow,missions=tuple(m for m in shadow.missions if m.id not in pending_generated)),
                         horizon,reserve_minutes=policy.reserve_minutes)
        export_limits = {(p.location,p.resource):p.surplus for p in safety}
        projections = predict(shadow,horizon,reserve_minutes=policy.reserve_minutes)
        requests, relaxed = [],{}
        if self.allocation:
            result = allocate(shadow,projections,replace(policy,horizon=horizon))
            relaxed = result.relaxed
            resources = {r.id:r for r in o.resources}
            ids = {m.id for m in o.missions}|set(o.generated_missions)
            rows = {(p.location,p.resource):p for p in projections}
            capacities = [s.cargo_capacity-sum(resources[r].cargo_volume*q for r,q in s.cargo.items())
                          for s in o.spacecraft if s.id not in o.busy_ships]
            largest = max(capacities,default=0)
            open_missions = sum(m.id not in o.assigned_missions for m in o.missions)
            request_limit = min(policy.max_requests,max(0,self.schedule_limits.missions-open_missions))
            for shipment in result.shipments:
                remaining = shipment.amount
                size = largest//resources[shipment.resource].cargo_volume
                p = rows[shipment.destination,shipment.resource]
                deadline = p.end if p.exhaustion is None or p.exhaustion<=o.time else int(p.exhaustion)
                while size and remaining and len(requests)<request_limit:
                    mid = f"proactive:{o.time}:{len(requests)}:{shipment.origin}:{shipment.destination}:{shipment.resource}"
                    while mid in ids: mid += ":next"
                    ids.add(mid)
                    q = min(size,remaining)
                    requests.append(Mission(mid,shipment.origin,shipment.destination,shipment.resource,q,deadline,
                                            2 if resources[shipment.resource].essential else 1,
                                            resources[shipment.resource].importance,release_time=o.time))
                    remaining -= q
            a = self.allocation_statistics
            a["calls"] += 1
            a["augmentations"] += result.augmentations
            a["flow_nodes_expanded"] += result.expanded
            a["candidate_nodes"] += result.candidate_nodes
            a["candidate_edges"] += result.candidate_edges
            a["reduced_calls"] += result.reduced
            stats["allocation_candidates"] += len(requests)
            self.graph_nodes += result.expanded+result.candidate_nodes
            self.states += result.expanded
        o = replace(o,missions=(*o.missions,*requests),generated_missions=o.generated_missions|{m.id for m in requests})
        base = replace(construction,plan=replace(construction.plan,transport_requests=()))
        order = sorted((m for m in o.missions if m.id not in o.assigned_missions),
                       key=lambda m:(-m.priority,-m.importance,m.deadline,m.id))
        if len(order)>self.schedule_limits.missions: stats["candidate_reductions"] += 1
        order = order[:self.schedule_limits.missions]
        incumbent = self.construct(o,base,order,export_limits)
        trials = []
        for i in range(1,len(order)):
            trial = list(order)
            trial[i-1],trial[i] = trial[i],trial[i-1]
            trials.append(trial)
            trials.append([order[i],*order[:i],*order[i+1:]])
            if len(trials)>=self.schedule_limits.local_trials: break
        for trial in trials[:self.schedule_limits.local_trials]:
            stats["local_trials"] += 1
            candidate = self.construct(o,base,trial,export_limits)
            incumbent = self.try_improvement(o,incumbent,candidate)
        # Keep the old commitments on ties. Their resources were released only in
        # a detached observation; the real transaction has not happened yet.
        old = tuple(j for j in observation.pending_jobs if j.id in removed)
        maps = ({m.id:m for m in o.missions},{s.id:s for s in o.spacecraft},{e.id:e for e in o.routes})
        chosen = incumbent.plan.jobs
        cancel = tuple(sorted(removed))
        if old and schedule_quality(chosen,*maps,self.risk_weight,self.uncertainty_policy,o)<=schedule_quality(old,*maps,self.risk_weight,self.uncertainty_policy,o):
            cancel = ()
            # Original holds can make proposed construction unaffordable.
            construction = super().schedule(replace(observation,missions=(),spacecraft=()))
            # Salvage compatible new work from the bounded trial without losing
            # the incumbent or running another routing/local-search round.
            retained = []
            view = replace(observation,missions=o.missions,generated_missions=o.generated_missions)
            for job in sorted(chosen,key=lambda j:(j.start,j.id)):
                if any(m in observation.assigned_missions for m in job.cargo_assignments): continue
                if not set(job.predecessors)<={j.id for j in retained}: continue
                candidate = replace(construction,plan=replace(construction.plan,jobs=tuple((*retained,job))))
                stats["retention_checks"] += 1
                try: validate_schedule(view,candidate)
                except ValidationError: continue
                retained.append(job)
            chosen = tuple(retained)
        if cancel:
            from .retained_validation import retain_equivalent
            chosen,cancel = retain_equivalent(observation,chosen,cancel)
        scheduled = defaultdict(int)
        for j in chosen:
            for m in requests:
                if m.id in j.cargo_assignments: scheduled[m.destination,m.cargo_type] += m.cargo_amount
        admitted = {mid for j in chosen for mid in j.cargo_assignments}
        requests = [m for m in requests if m.id in admitted]
        if self.allocation: self.allocation_statistics["requests"] += len(requests)
        requested = defaultdict(int)
        for m in requests: requested[m.destination,m.cargo_type] += m.cargo_amount
        demand_rows = tuple(AllocationDemand(o.time,p.end,p.location,p.resource,ceil(p.unmet),
                            relaxed.get((p.location,p.resource),0),requested[p.location,p.resource],
                            scheduled[p.location,p.resource],ceil(p.unmet)-scheduled[p.location,p.resource],
                            ceil(p.unmet)-p.demand) for p in projections if p.unmet)
        plan = replace(construction.plan,jobs=chosen,cancel_jobs=cancel,transport_requests=tuple(requests),
                       predicted_shortages=tuple(p.shortage(o.time) for p in projections if p.exhaustion is not None),
                       allocation_demands=demand_rows)
        proposal = Proposal(plan,construction.refuels)
        validate_schedule(observation,proposal)
        stats["replacements"] += len(cancel)
        self.states += stats["path_generated"]-before_states
        self.graph_nodes += stats["path_expanded"]+stats["heuristic_nodes"]-before_nodes
        self.candidates = stats["candidate_jobs"] + self.infrastructure_statistics["candidates"]
        return proposal
